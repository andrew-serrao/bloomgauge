import test from 'node:test';
import assert from 'node:assert/strict';

const {
  checkLabel,
  checkState,
  qualifyFromReply,
  qualifyHeadline,
  qualifyInfo,
  readQualify,
} = await import('./autopilot-qualify.ts');

// The shape native/autopilot_qualify.py view() returns.
const reply = (over = {}, checks = {}) => ({
  checks: [
    { key: 'macos', ok: true, value: '27.0' },
    { key: 'uptime', ok: true, value: 0.957 },
    { key: 'autopilot', ok: true, value: true },
    { key: 'models', ok: true, value: 3 },
  ].map((c) => ({ ...c, ...checks[c.key] })),
  qualifies: true,
  missing: [],
  utcDay: '2026-10-09',
  measuredSeconds: 36000,
  uptimeNeed: 0.9,
  minModels: 2,
  macosMajor: 27,
  ...over,
});

const labels = (q) => q.checks.map((c) => checkLabel(c, q));

test('all four met: you qualify, with short rows', () => {
  const q = readQualify(reply());
  assert.equal(q.qualifies, true);
  assert.equal(qualifyHeadline(q), 'You qualify so far');
  assert.deepEqual(labels(q), [
    'macOS 27',
    'Uptime 96% (need 90%)',
    'Autopilot on',
    '2+ models downloaded (3)',
  ]);
  assert.deepEqual(q.checks.map(checkState), ['met', 'met', 'met', 'met']);
});

test('failed checks are named in the headline, in order', () => {
  const q = readQualify(
    reply({}, {
      macos: { ok: false, value: '26.4' },
      models: { ok: false, value: 1 },
      uptime: { ok: false, value: 0.8 },
    }),
  );
  assert.equal(q.qualifies, false);
  assert.deepEqual(q.missing, ['macos', 'uptime', 'models']);
  assert.equal(
    qualifyHeadline(q),
    'Missing so far: macOS 27, 90% uptime, 2+ models',
  );
  assert.deepEqual(labels(q), [
    'macOS 27 (yours: 26.4)',
    'Uptime 80% (need 90%)',
    'Autopilot on',
    '2+ models downloaded (1)',
  ]);
  assert.equal(checkState(q.checks[0]), 'not met');
});

test('Autopilot off is missing', () => {
  const q = readQualify(reply({}, { autopilot: { ok: false, value: false } }));
  assert.equal(qualifyHeadline(q), 'Missing so far: Autopilot on');
});

test('unknowns: not known yet, never missing', () => {
  const q = readQualify(
    reply({}, { uptime: { ok: null, value: null }, models: { ok: null, value: null } }),
  );
  assert.equal(q.qualifies, null);
  assert.deepEqual(q.missing, []);
  assert.equal(qualifyHeadline(q), 'Not known yet');
  assert.deepEqual(labels(q).slice(1), [
    'Uptime not known yet (need 90%)',
    'Autopilot on',
    '2+ models downloaded',
  ]);
  assert.equal(checkState(q.checks[1]), 'not known yet');
});

test('a failure wins over an unknown, and the reply\'s own verdict is not trusted', () => {
  const q = readQualify(
    reply(
      { qualifies: true, missing: [] },
      { macos: { ok: null, value: null }, models: { ok: false, value: 0 } },
    ),
  );
  assert.equal(q.qualifies, false);
  assert.deepEqual(q.missing, ['models']);
});

test('missing, malformed or partial readings are null; never throws', () => {
  for (const bad of [
    undefined,
    null,
    'x',
    [],
    {},
    { checks: 'no' },
    reply({ checks: reply().checks.slice(1) }),
    reply({ checks: [...reply().checks, { key: 'models', ok: true, value: 2 }] }),
    reply({}, { uptime: { value: 1.5 } }),
    reply({}, { uptime: { value: Number.NaN } }),
    reply({}, { models: { value: -1 } }),
    reply({}, { models: { value: 2.5 } }),
    reply({}, { macos: { value: 27 } }),
    reply({}, { macos: { value: 'x'.repeat(40) } }),
    reply({}, { autopilot: { ok: 'yes' } }),
    reply({}, { autopilot: { value: 1 } }),
  ]) {
    assert.equal(readQualify(bad), null, JSON.stringify(bad));
  }
  const hostile = {
    get checks() {
      throw new Error('boom');
    },
  };
  assert.equal(readQualify(hostile), null);
});

test('rules fall back to the defaults; a bad day is dropped', () => {
  const q = readQualify(
    reply({ uptimeNeed: 'x', minModels: -2, macosMajor: null, utcDay: 'today' }),
  );
  assert.deepEqual([q.uptimeNeed, q.minModels, q.macosMajor, q.utcDay], [0.9, 2, 27, null]);
  assert.match(qualifyInfo(q)[1], /for today \(UTC\)/);
});

test('from the whole earnings reply', () => {
  assert.equal(qualifyFromReply({ enrolled: false, at: 1, qualify: reply() }).qualifies, true);
  assert.equal(qualifyFromReply({ enrolled: true, at: 1, qualify: null }), null);
  assert.equal(qualifyFromReply({ enrolled: true, at: 1 }), null); // older builds
  assert.equal(qualifyFromReply(null), null);
});

test('the ⓘ: Darkbloom\'s rules, UTC day, estimate, App Attest; plain words', () => {
  const info = qualifyInfo(readQualify(reply())).join(' ');
  assert.match(info, /^Darkbloom’s rules \(Oct 8\)/);
  assert.match(info, /110%/);
  assert.match(info, /whole UTC day/);
  assert.match(info, /Uptime is BloomGauge’s own estimate for today \(2026-10-09, UTC\)/);
  assert.match(info, /App Attest/);
  for (const q of [reply(), reply({}, { uptime: { ok: null, value: null } })]) {
    const v = readQualify(q);
    const all = [qualifyHeadline(v), ...labels(v), ...qualifyInfo(v)].join(' ');
    assert.doesNotMatch(all, /optimizer|terminal|darkbloom [a-z]+ --/i);
  }
});
