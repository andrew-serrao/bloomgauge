import test from 'node:test';
import assert from 'node:assert/strict';
import { registerHooks } from 'node:module';

// Node's test runner needs the bundler's extensionless TS resolution.
registerHooks({
  resolve(specifier, context, next) {
    return next(
      specifier === './darkbloom-setup' ? `${specifier}.ts` : specifier,
      context,
    );
  },
});
const { bloomHealth, advanceBloomStatus } = await import('./bloom-status.ts');
const data = (at) => ({
  at,
  earnings: { status: 'ok', updatedAt: at, error: null },
  provider: { online: true, tracking: { counting: true } },
  pulse: { status: 'live' },
});
const health = (d, now = 100, error = '', paused = false, visible = true) =>
  bloomHealth(d, now, 0, error, paused, visible);
test('green requires fresh dashboard and earnings, not merely a successful HTTP request', () => {
  assert.equal(health(data(100)).tone, 'green');
  assert.equal(
    health({ ...data(100), earnings: { status: 'stale', updatedAt: 0 } }).tone,
    'yellow',
  );
  assert.equal(
    health({ ...data(100), earnings: { status: 'ok', updatedAt: 20 } }).tone,
    'yellow',
  );
  assert.equal(
    health({ ...data(100), earnings: { status: 'ok', updatedAt: null } }).tone,
    'yellow',
  );
});
test('recent readings tolerate one transport failure without fabricated new readings', () => {
  const d = data(100);
  assert.equal(health(d, 101, 'HTTP 503').tone, 'green');
  assert.match(health(d, 101, 'HTTP 503').detail, /interrupted/);
  assert.equal(health(d, 111, 'HTTP 503').tone, 'yellow');
  assert.equal(health(d, 160, 'HTTP 503').tone, 'red');
  assert.equal(d.at, 100);
});
test('severely stale earnings and clock faults bypass grace', () => {
  for (const value of [
    { ...data(1000), earnings: { status: 'ok', updatedAt: 700 } },
    data(1006),
    data(NaN),
  ]) {
    const h = health(value, 1000);
    assert.equal(h.tone, 'red');
    assert.equal(h.urgent, true);
  }
  assert.equal(
    health({ ...data(100), earnings: { status: 'ok', updatedAt: 106 } }).tone,
    'red',
  );
  assert.equal(
    health(
      { ...data(980), earnings: { status: 'stale', updatedAt: 600 } },
      1000,
      'HTTP 503',
    ).tone,
    'red',
  );
});
test('missing first load becomes attention after a minute; never green', () => {
  assert.equal(bloomHealth(null, 105, 100, '', false, true).tone, 'yellow');
  assert.equal(
    bloomHealth(null, 160, 100, 'HTTP 503', false, true).tone,
    'red',
  );
});
test('provider stopped or unready is distinct from lost dashboard transport', () => {
  assert.equal(
    health({ ...data(100), provider: { online: false } }).tone,
    'yellow',
  );
  assert.equal(
    health({
      ...data(100),
      provider: { online: true, tracking: { counting: false } },
    }).tone,
    'yellow',
  );
  for (const status of ['paused', 'offline', 'stale'])
    assert.equal(health({ ...data(100), pulse: { status } }).tone, 'yellow');
});
test('steady statistics pauses are neutral with the backend’s reason; transient ones stay Updating', () => {
  const paused = (detail) =>
    health({
      ...data(100),
      provider: { online: true, tracking: { counting: false, detail } },
      pulse: { status: 'paused' },
    });
  for (const detail of [
    "Statistics paused · gemma-4-26b isn't loaded right now. Counting resumes when Darkbloom loads it again.",
    'Statistics paused · a pair counts only while both models are loaded. Not loaded now: a.',
    'Statistics paused · none of the 3 models your provider offers are loaded yet.',
    'Models loaded · waiting to observe fresh serving output from this model set.',
    'Per-model statistics need one model or a pair. Darkbloom manages the 4 models this Mac offers; pick one model in Model controls to record them.',
    'Statistics paused · matching this Mac and its selected models to the provider roster.',
    'Statistics paused · the Darkbloom network hasn’t cleared this Mac to serve yet (it checks each new session). Counting starts when it does.',
  ]) {
    const h = paused(detail);
    assert.equal(h.tone, 'neutral', detail);
    assert.equal(h.label, 'Connected');
    // In the glossary's words: "Counting paused" (spec §6).
    assert.ok(
      h.detail.endsWith(
        detail.replace(/^Statistics paused/, 'Counting paused'),
      ),
    );
  }
  for (const detail of [
    'Statistics paused · model switching, loading or pre-warming.',
    'Statistics paused · waiting for fresh model readings.',
    undefined,
  ]) {
    const h = paused(detail);
    assert.equal(h.tone, 'yellow');
    assert.equal(h.label, undefined);
  }
  const unmatched = health({ ...data(100), pulse: { status: 'unmatched' } });
  assert.equal(unmatched.tone, 'neutral');
  assert.match(unmatched.detail, /matches this Mac to its session/);
});
test('steady-pause phrases still match the backend’s messages', async () => {
  const fs = await import('node:fs');
  const { steadyPauseDetails } = await import('./bloom-status.ts');
  const source = ['model_readiness.py', 'provider_reporting.py']
    .map((f) =>
      fs.readFileSync(new URL(`../native/${f}`, import.meta.url), 'utf8'),
    )
    .join('\n');
  for (const phrase of steadyPauseDetails)
    assert.ok(source.includes(phrase), phrase);
});
test('earnings freshness follows the collector’s poll interval', () => {
  const at = (updatedAt, pollSeconds) =>
    health({
      ...data(100),
      earnings: { status: 'ok', updatedAt, error: null, pollSeconds },
    }).tone;
  // 20 s polls: fresh for 45 s, the backend's own window (was 60 s).
  assert.equal(at(56, 20), 'green');
  assert.equal(at(50, 20), 'yellow');
  assert.equal(at(50, undefined), 'yellow');
  // Slower polls widen both limits.
  assert.equal(at(50, 60), 'green');
  assert.equal(at(-250, 60), 'yellow');
  assert.equal(at(-900, 60), 'red');
});
test('paused and background use neutral, not green or false outage', () => {
  assert.equal(health(null, 100, 'HTTP 503', true).tone, 'neutral');
  assert.equal(health(data(1), 100, '', false, false).tone, 'neutral');
});
test('brief degradation does not flap; sustained degradation changes at five seconds', () => {
  let s = advanceBloomStatus(null, { tone: 'green', detail: '' }, 0);
  s = advanceBloomStatus(s, { tone: 'yellow', detail: '' }, 1);
  assert.equal(s.tone, 'green');
  s = advanceBloomStatus(s, { tone: 'green', detail: '' }, 3);
  assert.equal(s.tone, 'green');
  s = advanceBloomStatus(s, { tone: 'yellow', detail: '' }, 4);
  s = advanceBloomStatus(s, { tone: 'yellow', detail: '' }, 8);
  assert.equal(s.tone, 'green');
  s = advanceBloomStatus(s, { tone: 'yellow', detail: '' }, 9);
  assert.equal(s.tone, 'yellow');
});
test('recovery must stay healthy for ten seconds, including after repeated flaps', () => {
  let s = advanceBloomStatus(null, { tone: 'red', detail: '' }, 0);
  s = advanceBloomStatus(s, { tone: 'green', detail: '' }, 1);
  assert.equal(s.tone, 'red');
  s = advanceBloomStatus(s, { tone: 'green', detail: '' }, 10);
  assert.equal(s.tone, 'red');
  s = advanceBloomStatus(s, { tone: 'yellow', detail: '' }, 11);
  assert.equal(s.tone, 'yellow');
  s = advanceBloomStatus(s, { tone: 'green', detail: '' }, 12);
  s = advanceBloomStatus(s, { tone: 'green', detail: '' }, 22);
  assert.equal(s.tone, 'green');
});
test('hard faults and intentional pauses are immediate; backward clock resets debounce', () => {
  let s = advanceBloomStatus(null, { tone: 'green', detail: '' }, 100);
  s = advanceBloomStatus(s, { tone: 'red', detail: '', urgent: true }, 101);
  assert.equal(s.tone, 'red');
  s = advanceBloomStatus(s, { tone: 'neutral', detail: '' }, 102);
  assert.equal(s.tone, 'neutral');
  s = advanceBloomStatus(s, { tone: 'yellow', detail: '' }, 103);
  assert.equal(s.tone, 'yellow');
  s = advanceBloomStatus(s, { tone: 'green', detail: '' }, 104);
  s = advanceBloomStatus(s, { tone: 'green', detail: '' }, 90);
  assert.equal(s.tone, 'yellow');
  assert.equal(s.since, 90);
});
test('the first healthy reading after load shows Live at once; later dips still wait ten seconds', () => {
  let s = advanceBloomStatus(null, { tone: 'yellow', detail: '' }, 0);
  assert.equal(s.tone, 'yellow');
  s = advanceBloomStatus(s, { tone: 'green', detail: '' }, 2);
  assert.equal(s.tone, 'green');
  s = advanceBloomStatus(s, { tone: 'yellow', detail: '' }, 3);
  s = advanceBloomStatus(s, { tone: 'yellow', detail: '' }, 9);
  assert.equal(s.tone, 'yellow');
  s = advanceBloomStatus(s, { tone: 'green', detail: '' }, 10);
  assert.equal(s.tone, 'yellow');
});

test('a brand-new Mac reads “Setting up”, not a red Attention', () => {
  const steps = {
    installed: false,
    signedIn: false,
    modelDownloaded: false,
    started: false,
    approved: false,
  };
  const fresh = {
    at: 1000,
    earnings: {
      status: 'missing',
      updatedAt: null,
      error: 'No Darkbloom login found.',
    },
    provider: { online: false },
    darkbloomSetup: { show: true, steps },
  };
  const health = bloomHealth(fresh, 1001, 0, '', false, true);
  assert.equal(health.tone, 'neutral');
  assert.equal(health.label, 'Setting up');
  assert.match(health.detail, /Earnings → My Macs has the steps/);
  // Once the Mac serves (card gone), the usual rules apply again.
  const served = { ...fresh, darkbloomSetup: { show: false, steps } };
  assert.notEqual(
    bloomHealth(served, 1001, 0, '', false, true).label,
    'Setting up',
  );
  // BloomGauge's own faults still show while setting up.
  assert.equal(bloomHealth(fresh, 1100, 0, '', false, true).tone, 'red');
  // A malformed part never hides a problem.
  assert.notEqual(
    bloomHealth(
      { ...fresh, darkbloomSetup: { show: 'yes' } },
      1001,
      0,
      '',
      false,
      true,
    ).label,
    'Setting up',
  );
});

// 1.61 G3: while the collector sends a fresh switch readout, its header light answers
// "is a model ready?" (Ready, Switching, Checking, Not ready), in place of the provider,
// statistics and Pulse checks. BloomGauge's own freshness checks still come first.
const light = (tone, text) => ({ tone, text });
const withReadout = (
  d,
  l,
  now = 100,
  error = '',
  paused = false,
  visible = true,
) => bloomHealth(d, now, 0, error, paused, visible, l);
test('the readout names the header light: Ready, Switching, Not ready, Checking', () => {
  const ready = withReadout(data(100), light('ok', 'Ready'));
  assert.deepEqual(
    [ready.tone, ready.label, ready.immediate],
    ['green', 'Ready', true],
  );
  const switching = withReadout(data(100), light('work', 'Switching'));
  assert.deepEqual(
    [switching.tone, switching.label, switching.immediate],
    ['purple', 'Switching', true],
  );
  const notReady = withReadout(data(100), light('bad', 'Not ready'));
  assert.deepEqual(
    [notReady.tone, notReady.label, notReady.immediate],
    ['red', 'Not ready', true],
  );
  const checking = withReadout(data(100), light('idle', 'Checking'));
  assert.deepEqual(
    [checking.tone, checking.label, checking.immediate],
    ['neutral', 'Checking', true],
  );
  // No detail ever says "Updating": the vague word is gone while a readout answers.
  for (const h of [ready, switching, notReady, checking])
    assert.doesNotMatch(`${h.label} ${h.detail}`, /Updating/);
});
test('the readout replaces the older readiness rules, not the freshness ones', () => {
  // Statistics paused for a steady reason, Darkbloom offline, the Pulse stale: the old
  // rules said Connected, a stopped provider or Updating; a ready model reads Ready.
  const quiet = {
    ...data(100),
    provider: {
      online: true,
      tracking: { counting: false, detail: "GPT-OSS isn't loaded right now" },
    },
  };
  assert.equal(health(quiet).tone, 'neutral');
  assert.equal(withReadout(quiet, light('ok', 'Ready')).tone, 'green');
  const offline = { ...data(100), provider: { online: false } };
  assert.equal(health(offline).tone, 'yellow');
  assert.equal(withReadout(offline, light('ok', 'Ready')).tone, 'green');
  const stale = { ...data(100), pulse: { status: 'stale' } };
  assert.equal(health(stale).tone, 'yellow');
  assert.equal(withReadout(stale, light('ok', 'Ready')).tone, 'green');
  // Stale earnings, an old dashboard reading, a clock fault, setup and a paused view
  // still win over a ready model.
  assert.equal(
    withReadout(
      { ...data(100), earnings: { status: 'stale', updatedAt: 0 } },
      light('ok', 'Ready'),
    ).tone,
    'yellow',
  );
  assert.equal(
    withReadout(data(100), light('ok', 'Ready'), 112).tone,
    'yellow',
  );
  assert.equal(withReadout(data(100), light('ok', 'Ready'), 170).tone, 'red');
  assert.equal(withReadout(data(1006), light('ok', 'Ready')).urgent, true);
  assert.equal(
    withReadout(data(100), light('work', 'Switching'), 100, '', true).tone,
    'neutral',
  );
  assert.equal(
    withReadout(data(100), light('work', 'Switching'), 100, '', false, false)
      .tone,
    'neutral',
  );
  // Before the first dashboard reading there is nothing to call ready.
  assert.equal(
    bloomHealth(null, 105, 100, '', false, true, light('ok', 'Ready')).tone,
    'yellow',
  );
  // An interrupted refresh is still said.
  assert.match(
    withReadout(data(100), light('ok', 'Ready'), 101, 'HTTP 503').detail,
    /interrupted/,
  );
});
test('with no readout the older rules are unchanged', () => {
  const d = data(100);
  assert.deepEqual(withReadout(d, null), health(d));
  const paused = { ...d, pulse: { status: 'paused' } };
  assert.deepEqual(withReadout(paused, null), health(paused));
  assert.equal(health(paused).tone, 'yellow');
});
test('the readout is shown at once, in both directions', () => {
  let s = advanceBloomStatus(null, { tone: 'green', detail: '' }, 0);
  s = advanceBloomStatus(s, { tone: 'green', detail: '' }, 1);
  const work = { tone: 'purple', detail: '', immediate: true };
  s = advanceBloomStatus(s, work, 2);
  assert.equal(s.tone, 'purple');
  // Ready again: no ten-second wait, the card already says so.
  s = advanceBloomStatus(s, { tone: 'green', detail: '', immediate: true }, 3);
  assert.equal(s.tone, 'green');
  // A switching light never outlives its reading.
  s = advanceBloomStatus(s, work, 4);
  s = advanceBloomStatus(s, { tone: 'yellow', detail: '' }, 5);
  assert.equal(s.tone, 'yellow');
});
test('1.62 polish: Pause live view is in the status panel, not the top bar', async () => {
  const fs = await import('node:fs');
  const read = (f) =>
    fs.readFileSync(new URL(`../${f}`, import.meta.url), 'utf8');
  const panel = read('components/dashboard/bloom-status.tsx');
  // Same toggle as the old top-bar button, with its words, inside the panel the pill opens.
  const details = panel.slice(
    panel.indexOf('<div className="bloom-status-details">'),
  );
  assert.match(details, /onClick=\{\(\) => onPausedChange\(!paused\)\}/);
  assert.match(details, /\{paused \? 'Resume live view' : 'Pause live view'\}/);
  const page = read('app/page.tsx');
  assert.match(page, /<BloomStatus[\s\S]*?onPausedChange=\{setPaused\}\s*\/>/);
  const header = page.slice(
    page.indexOf('<div className="header-actions">'),
    page.indexOf('</header>'),
  );
  assert.doesNotMatch(header, /setPaused\(!paused\)|<Pause |<Play /);
});
