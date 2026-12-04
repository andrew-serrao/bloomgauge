// Help › Activity log (lib/activity-log.ts): the reader, a sentence for every event and every
// word the event log can carry (native/bloom_events.py, checked against the Mac's own table), the
// money and time text, and the day headings.
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import test from 'node:test';
import {
  WORDS,
  byDay,
  dayText,
  describe,
  payText,
  readActivityFeed,
  say,
  secondsText,
  usdText,
} from './activity-log.ts';

const event = (name, fields = {}, at = 1_790_000_000, kind = 'models') => ({
  at,
  event: name,
  kind,
  fields,
});
const feed = (over = {}) => ({
  available: true,
  keepDays: 30,
  logging: true,
  total: 1,
  counts: { models: 1 },
  families: [{ key: 'models', label: 'Models' }],
  events: [event('app.action', { what: 'restart', result: 'ok' })],
  more: false,
  ...over,
});

test('the reader keeps a whole answer and refuses a broken one', () => {
  const ok = readActivityFeed(feed());
  assert.equal(ok.events.length, 1);
  assert.equal(ok.events[0].fields.what, 'restart');
  assert.equal(readActivityFeed(null), null);
  assert.equal(readActivityFeed({ available: false }), null);
  assert.equal(readActivityFeed(feed({ more: 'yes' })), null);
  assert.equal(readActivityFeed(feed({ counts: { models: -1 } })), null);
  assert.equal(readActivityFeed(feed({ families: [{ key: 'x' }] })), null);
  assert.equal(
    readActivityFeed(feed({ events: [{ at: 1, event: 'x' }] })),
    null,
  );
  assert.equal(
    readActivityFeed(feed({ events: [event('x', { a: { b: 1 } })] })),
    null,
    'a field that is neither a word nor a number',
  );
  assert.equal(
    readActivityFeed(feed({ events: [event('x', { a: -1 })] })),
    null,
  );
});

test('a Manager switch reads as a sentence with its facts', () => {
  const line = describe(
    event('darkbloom.cmd', {
      kind: 'switch',
      model: 'gemma-4-26b-qat-4bit',
      why: 'manager',
      result: 'ok',
      seconds: 41,
    }),
  );
  assert.equal(line.title, 'Switched model to Gemma 4 26B');
  assert.deepEqual(line.meta, ['The Manager', '41 s']);
  assert.equal(line.tone, 'plain');
});

test('a command that failed or was refused is flagged and says why', () => {
  const failed = describe(
    event('darkbloom.cmd', { kind: 'restart', result: 'timeout', seconds: 90 }),
  );
  assert.equal(failed.title, 'Restarted Darkbloom');
  assert.equal(failed.tone, 'warn');
  assert.deepEqual(failed.meta, ['timed out', '90 s']);
  const refused = describe(
    event('darkbloom.cmd', { kind: 'start', result: 'refused-autopilot' }),
  );
  assert.equal(refused.tone, 'warn');
  assert.match(refused.meta[0], /Autopilot/);
});

test('the Manager’s decision, with what it compared and the pay in hundredths of a cent', () => {
  const decide = describe(
    event('manager.decide', {
      action: 'excursion',
      to: 'qwen3.6-35b',
      gain: 38,
      weighed: 4,
    }),
  );
  assert.match(decide.title, /^Chose to try Qwen/);
  assert.deepEqual(decide.meta, ['+38% expected', '4 models compared']);
  const hold = describe(
    event('manager.decide', {
      action: 'hold',
      from: 'gemma-4-26b-qat-4bit',
      gate: 'dwell',
    }),
  );
  assert.equal(hold.title, 'Held on Gemma 4 26B');
  assert.deepEqual(hold.meta, ['Minimum run not over']);
  const weigh = describe(
    event('manager.weigh', {
      model: 'qwen3.6-35b',
      pay: 22,
      ratio: 138,
      why: 'under-1.5x-home',
    }),
  );
  assert.deepEqual(weigh.meta, [
    '$0.0022/h',
    '138% of what runs',
    'Under 1.5× what runs',
  ]);
});

test('pay and times use the app’s own style', () => {
  assert.equal(payText(22), '$0.0022/h');
  assert.equal(payText(1300), '$0.13/h');
  assert.equal(usdText(0), '$0.00');
  assert.equal(usdText(0.0153), '$0.015');
  assert.equal(secondsText(41), '41 s');
  assert.equal(secondsText(90), '90 s');
  assert.equal(secondsText(180), '3 min');
  assert.equal(secondsText(7500), '2 h 5 min');
});

test('an event with fields missing never prints a blank or "undefined"', () => {
  for (const name of [
    'darkbloom.cmd',
    'service.state',
    'pick.received',
    'pick.done',
    'mode.change',
    'manager.decide',
    'manager.weigh',
    'op.step',
    'op.wait',
    'op.blocked',
    'op.timeout',
    'request.watch',
    'stall.step',
    'shadow.move',
    'shadow.home',
    'setup.step',
    'app.action',
    'alert.sent',
    'setting.change',
    'control.request',
    'levels.set',
    'estimate.input',
    'estimate.shared',
    'flag.prompt',
    'flag.estgap',
    'standard.veto',
    'recommend.follow',
    'recommend.move',
    'recommend.change',
    'recommend.hour',
    'nomodel.alert',
    'nomodel.clear',
    'manager.choice',
    'manager.hold',
  ]) {
    const line = describe(event(name));
    assert.ok(line.title.length > 3, name);
    for (const s of [line.title, ...line.meta])
      assert.doesNotMatch(s, /undefined|null|NaN|\[object/, name);
  }
});

test('a word the page does not know reads as itself, not blank', () => {
  assert.equal(say('why', 'brand-new-reason'), 'brand new reason');
  assert.equal(say('nope', 'x-y'), 'x y');
  assert.equal(say('why', undefined), '');
  assert.equal(describe(event('future.event')).title, 'future event');
});

test('every event the Mac can write has a sentence, and every word it can carry has a phrase', (t) => {
  const run = spawnSync(
    'python3',
    [
      '-I',
      '-c',
      'import sys, json; sys.path.insert(0, "native"); import bloom_events as b, activity_log as a;' +
        'print(json.dumps({"lists": {k: list(v) for k, v in b._LISTS.items()}, "events": {e: [list(p) for p in s] for e, s in b._SPEC.items()}, "families": a.FAMILY_OF}))',
    ],
    { cwd: new URL('../', import.meta.url), encoding: 'utf8' },
  );
  if (run.status !== 0) return t.skip('no python3 to read the event table');
  const { lists, events, families } = JSON.parse(run.stdout);
  // pick.received from / mode.change to are read straight from the field, not through WORDS.
  const direct = new Set(['mode', 'source']);
  for (const [list, words] of Object.entries(lists)) {
    if (direct.has(list)) continue;
    assert.ok(WORDS[list], `a phrase list for ${list}`);
    for (const word of words) assert.ok(WORDS[list][word], `${list}: ${word}`);
  }
  // Lists whose own PR (#131) is not in this branch yet; the phrases are staged here. Remove one
  // as it lands.
  const pending = new Set(['nomodel-why']);
  for (const list of Object.keys(WORDS))
    assert.ok(
      lists[list] || pending.has(list),
      `${list} is not a list on the Mac`,
    );
  for (const name of Object.keys(events)) {
    assert.ok(families[name], `${name} has a filter`);
    const title = describe(event(name)).title;
    assert.notEqual(
      title,
      name.replace(/[._]/g, ' '),
      `${name} has its own sentence`,
    );
  }
});

test('day headings: today, yesterday, then the date; newest first stays in order', () => {
  const now = new Date(2026, 9, 27, 15, 0, 0).getTime() / 1000;
  const at = (d, h, m = 0) => new Date(2026, 9, d, h, m, 0).getTime() / 1000;
  assert.equal(dayText(at(27, 9), now), 'Today');
  assert.equal(dayText(at(26, 23), now), 'Yesterday');
  assert.match(dayText(at(24, 9), now), /Oct 24/);
  const days = byDay(
    [
      event('a', {}, at(27, 14)),
      event('b', {}, at(27, 9)),
      event('c', {}, at(26, 20)),
      event('d', {}, at(24, 8)),
    ],
    now,
  );
  assert.deepEqual(
    days.map((d) => [d.heading.slice(0, 5), d.events.length]),
    [
      ['Today', 2],
      ['Yeste', 1],
      ['Sat, ', 1],
    ],
  );
});

test('Export my data offers the earnings, the hourly snapshots and the activity log', async () => {
  const { readFileSync } = await import('node:fs');
  const source = readFileSync('components/dashboard/export-data.tsx', 'utf8');
  for (const url of [
    '/api/export/earnings?timezone=',
    '/api/activity/export?what=hours&timezone=',
    '/api/activity/export?what=log&timezone=',
  ])
    assert.ok(source.includes(url), url);
});

test('the Activity log never says home (Andrew, Oct 29: no home model, no mention of it)', async () => {
  const { readFileSync } = await import('node:fs');
  const source = readFileSync(new URL('./activity-log.ts', import.meta.url), 'utf8').replace(
    /\/\/.*$|\/\*[\s\S]*?\*\//gm,
    '',
  );
  // Codes keep their names ('return-home', 'no-home'); only words a person reads change.
  for (const m of source.matchAll(/:\s*'([^'\n]*)'|`([^`\n]*)`/g)) {
    const words = (m[1] ?? m[2]).replace(/\$\{[^}]*\}/g, '');
    assert.doesNotMatch(words, /\b[Hh]ome\b/, words);
  }
});
