// Anonymous feature counts, the page's side: the allow-list, the counter (batches, the cap,
// nothing before the Mac says so, tasks and their clicks, the 10-minute drop-off), the local
// API calls, where it is wired in, and the words ("anonymous usage data" with a link; no card,
// no setup checkbox: Andrew, Oct 2 23:05). No network: every request goes to a stub.
import assert from 'node:assert/strict';
import fs from 'node:fs';
import { registerHooks } from 'node:module';
import test from 'node:test';
import { fileURLToPath, pathToFileURL } from 'node:url';

const root = new URL('../', import.meta.url);
// The bundler's resolution: extensionless .ts imports between lib files.
registerHooks({
  resolve(specifier, context, next) {
    const parent = context.parentURL ?? '';
    if (
      (specifier.startsWith('./') || specifier.startsWith('../')) &&
      parent.startsWith(root.href) &&
      !parent.includes('/node_modules/')
    ) {
      const base = fileURLToPath(new URL(specifier, parent));
      for (const file of [base, base + '.ts'])
        if (fs.existsSync(file) && fs.statSync(file).isFile())
          return { url: pathToFileURL(file).href, shortCircuit: true };
    }
    return next(specifier, context);
  },
});

const {
  featureActions,
  featureEvents,
  featureScreens,
  featureSections,
  featureTasks,
  isFeatureEvent,
  stepBucket,
} = await import('./feature-events.ts');
const {
  FEATURE_CAP,
  FEATURE_COUNTS_PRIVACY_URL,
  FLUSH_MS,
  REVISIT_MS,
  TASK_TIMEOUT_MS,
  USAGE_CHOICE_EVENT,
  createFeatureCounter,
  featureCountsCopy,
  isStep,
  readFeatureCounts,
  readFeatureCountsView,
  sendFeatureCounts,
} = await import('./feature-counts.ts');
const { USAGE_RETENTION_DAYS, developerNote } =
  await import('./usage-retention.ts');

const read = (path) => fs.readFileSync(new URL(path, root), 'utf8');
const on = {
  available: true,
  on: true,
  counting: true,
  ask: false,
  askFor: [],
};
// Not agreed (an updated install without usage sharing), or turned off: the same to the page.
const notYet = {
  available: true,
  on: false,
  counting: false,
  ask: false,
  askFor: [],
};
const off = {
  available: true,
  on: false,
  counting: false,
  ask: false,
  askFor: [],
};

/** A counter with a hand-wound clock and timers, and a stub Mac. */
function harness({ view = on, answers = [] } = {}) {
  const h = {
    now: 1_000_000,
    timers: [],
    posts: [],
    reads: 0,
    view,
    answers: [...answers],
  };
  h.counter = createFeatureCounter({
    now: () => h.now,
    post: async (counts, leaving) => {
      h.posts.push({ counts, leaving });
      const answer = h.answers.length ? h.answers.shift() : h.view;
      return answer;
    },
    read: async () => {
      h.reads++;
      return h.view;
    },
    setTimer: (run, ms) => {
      const timer = { run, ms };
      h.timers.push(timer);
      return timer;
    },
    clearTimer: (timer) => {
      h.timers = h.timers.filter((t) => t !== timer);
    },
  });
  /** Run the timers due, as the page would after `ms`. */
  h.wait = async (ms = FLUSH_MS) => {
    h.now += ms;
    const due = h.timers.filter((t) => t.ms <= ms);
    h.timers = h.timers.filter((t) => t.ms > ms);
    for (const t of due) t.run();
    await new Promise((resolve) => setImmediate(resolve));
    await new Promise((resolve) => setImmediate(resolve));
  };
  return h;
}

test('the allow-list: 79 names, each the contract’s shape, the same as the Mac’s', () => {
  assert.equal(featureEvents.length, 19 + 1 + 23 + 6 * 6); // + the Advanced row
  assert.equal(new Set(featureEvents).size, featureEvents.length);
  for (const name of featureEvents) {
    assert.match(name, /^(screen|action|task)(\.[a-z0-9_]{1,40}){1,3}$/, name);
    assert.ok(name.length <= 64, name);
    assert.ok(isFeatureEvent(name));
  }
  assert.equal(isFeatureEvent('screen.secret'), false);
  assert.equal(isFeatureEvent(3), false);
  // native/feature_counts.py lists the same names in the same order.
  const python = read('native/feature_counts.py');
  const quoted = (block) =>
    [...block.matchAll(/'([a-z0-9_.]+)'/g)].map((m) => m[1]);
  const between = (start) => {
    const from = python.indexOf(start);
    return python.slice(from, python.indexOf('\n)', from));
  };
  assert.deepEqual(quoted(between('SCREENS = (')), [
    ...Object.values(featureScreens),
    ...Object.values(featureSections),
  ]);
  assert.deepEqual(quoted(between('ACTIONS = (')), [...featureActions]);
  assert.deepEqual(quoted(between('TASKS = (')), [...featureTasks]);
  // Worst case, every name at the cap: well inside the 4 KB the contract allows.
  const body = JSON.stringify({
    version: '999.999.9999',
    counts: Object.fromEntries(featureEvents.map((e) => [e, FEATURE_CAP])),
  });
  assert.ok(body.length <= 4096, String(body.length));
});

test('every screen the app has is counted, and nothing else', () => {
  const navigation = read('components/dashboard/app-navigation.tsx');
  const block = navigation.slice(
    navigation.indexOf('const appSections = ['),
    navigation.indexOf('] as const;'),
  );
  const screens = [...block.matchAll(/\['([a-z-]+)', '[^']+'\]/g)].map(
    (m) => m[1],
  );
  assert.equal(screens.length, 16);
  // `reliability` had a screen for a day (beta 55), `fleet` and `demand` until 1.63 (a closed
  // row on, and part of, Analysis › Network now); their names stay in the list until
  // native/feature_counts.py drops them, so they are the names no screen counts.
  assert.deepEqual(
    Object.keys(featureScreens).sort(),
    [...screens, 'reliability', 'fleet', 'demand'].sort(),
  );
  // One visit per screen shown, from the navigation itself.
  assert.match(
    navigation,
    /useEffect\(\(\) => countScreen\(screen\), \[screen\]\);/,
  );
});

test('clicks it took, in four buckets', () => {
  assert.deepEqual([1, 2, 3, 4, 5, 9, 40].map(stepBucket), [
    '1',
    '2',
    '3_4',
    '3_4',
    '5_plus',
    '5_plus',
    '5_plus',
  ]);
});

test('counts go in one batch, capped at 50 a name, not one request per click', async () => {
  const h = harness();
  await h.counter.refresh();
  for (let i = 0; i < 70; i++) h.counter.count('screen.earnings.overview');
  h.counter.count('action.model_switch');
  h.counter.count('screen.not_on_the_list');
  assert.equal(h.timers.length, 1);
  assert.equal(h.timers[0].ms, FLUSH_MS);
  assert.deepEqual(h.posts, []);
  await h.wait();
  assert.deepEqual(h.posts, [
    {
      counts: { 'screen.earnings.overview': 50, 'action.model_switch': 1 },
      leaving: false,
    },
  ]);
  assert.deepEqual(h.counter.pending(), {});
  await h.wait();
  assert.equal(h.posts.length, 1); // nothing more to send
});

test('nothing is counted until the Mac says so, and off throws counts away', async () => {
  // Not known yet: counts wait; the Mac says not on (no consent yet): thrown away, nothing sent.
  const h = harness({ view: notYet });
  h.counter.count('screen.more');
  h.counter.taskStart('switch_model');
  await h.wait();
  assert.equal(h.reads, 1);
  assert.deepEqual(h.posts, []);
  assert.deepEqual(h.counter.pending(), {});
  assert.deepEqual(h.counter.open(), []);
  h.counter.count('screen.more');
  assert.deepEqual(h.counter.pending(), {}); // not even kept
  assert.equal(h.timers.length, 0);
  // Usage sharing turned on, or the switch: counting from then on.
  h.counter.apply(on);
  h.counter.count('screen.more');
  await h.wait();
  assert.deepEqual(
    h.posts.map((p) => p.counts),
    [{ 'screen.more': 1 }],
  );
  // Turned off (the switch here or on the phone, or usage sharing): what waits is dropped, and
  // open tasks with it.
  h.counter.count('screen.macs');
  h.counter.taskStart('report_problem');
  h.counter.apply(off);
  assert.deepEqual(h.counter.pending(), {});
  assert.deepEqual(h.counter.open(), []);
  await h.wait();
  assert.equal(h.posts.length, 1);
});

test('a batch that didn’t arrive is kept and tried again', async () => {
  const h = harness({ answers: [null] });
  await h.counter.refresh();
  h.counter.count('screen.more');
  await h.wait();
  assert.equal(h.posts.length, 1);
  assert.deepEqual(h.counter.pending(), { 'screen.more': 1 });
  h.counter.count('screen.more');
  await h.wait(FLUSH_MS * 2);
  assert.deepEqual(h.posts[1].counts, { 'screen.more': 2 });
  assert.deepEqual(h.counter.pending(), {});
});

test('a task: start, each click a step, done with its bucket', async () => {
  const h = harness();
  await h.counter.refresh();
  h.counter.taskStart('switch_model'); // the list opened: step 1
  h.counter.taskStep(); // a model
  h.counter.taskStep(); // Switch
  h.counter.taskStart('switch_model'); // opened again: the same task goes on
  h.counter.taskStep(); // the confirmation's Switch
  h.counter.taskDone('switch_model');
  h.counter.taskDone('switch_model'); // once
  h.counter.taskDone('pin_model'); // never started: nothing
  assert.deepEqual(h.counter.pending(), {
    'task.switch_model.start': 1,
    'task.switch_model.done': 1,
    'task.switch_model.steps_3_4': 1,
  });
  // A task done at once is one step.
  h.counter.taskStart('why_not_earning');
  h.counter.taskDone('why_not_earning');
  assert.equal(h.counter.pending()['task.why_not_earning.steps_1'], 1);
  // Many clicks: 5 or more.
  h.counter.taskStart('report_problem');
  for (let i = 0; i < 8; i++) h.counter.taskStep();
  h.counter.taskDone('report_problem');
  assert.equal(h.counter.pending()['task.report_problem.steps_5_plus'], 1);
});

test('a task not done within 10 minutes counts as start only', async () => {
  const h = harness();
  await h.counter.refresh();
  h.counter.taskStart('add_mac');
  h.now += TASK_TIMEOUT_MS + 1;
  h.counter.taskDone('add_mac');
  assert.deepEqual(h.counter.pending(), { 'task.add_mac.start': 1 });
  // Started again later: a new start, and done in time this time.
  h.counter.taskStart('add_mac');
  h.now += TASK_TIMEOUT_MS - 1;
  h.counter.taskStep();
  h.counter.taskDone('add_mac');
  assert.deepEqual(h.counter.pending(), {
    'task.add_mac.start': 2,
    'task.add_mac.done': 1,
    'task.add_mac.steps_2': 1,
  });
});

test('screens: once per visit; back after five minutes away is a new visit', async () => {
  const h = harness();
  await h.counter.refresh();
  h.counter.screen('screen.earnings.overview');
  h.counter.visibility(true);
  await h.wait(0);
  assert.equal(h.posts.at(-1).leaving, true); // hidden: what waits goes now
  h.now += REVISIT_MS - 1;
  h.counter.visibility(false);
  assert.deepEqual(h.counter.pending(), {});
  h.counter.visibility(true);
  h.now += REVISIT_MS;
  h.counter.visibility(false);
  assert.deepEqual(h.counter.pending(), { 'screen.earnings.overview': 1 });
});

test('a step is a click on a button, link or control; a label leaves it to its control', () => {
  const element = (match) => ({ closest: (selector) => match(selector) });
  assert.equal(isStep(element(() => ({}))), true);
  assert.equal(isStep(element(() => null)), false);
  assert.equal(isStep(null), false);
  assert.equal(isStep({}), false);
  const selector = (read('lib/feature-counts.ts').match(
    /STEP_TARGETS =\s*'([^']+)'/,
  ) ?? [])[1];
  assert.ok(selector.includes('button'));
  assert.ok(!/\blabel\b/.test(selector));
  // Counted in the capture phase, before the click's own handler can finish a task.
  assert.match(
    read('lib/feature-counts.ts'),
    /if \(event\.isTrusted && isStep\(event\.target\)\) counter\.taskStep\(\);\s*\},\s*true,/,
  );
});

test('the Mac’s view, read strictly', () => {
  assert.deepEqual(readFeatureCounts(on), on);
  assert.deepEqual(readFeatureCounts({ ...on, on: false }), off);
  assert.deepEqual(readFeatureCounts({ ...on, available: false }), {
    available: false,
    on: false,
    counting: false,
    ask: false,
    askFor: [],
  });
  // The quiet ask: only where the switch is available, and about something without an answer
  // (POST replies leave it out). Both, or pay summaries alone (Andrew, Oct 3 11:48).
  const both = { ask: true, askFor: ['counts', 'pay'] };
  assert.deepEqual(readFeatureCounts({ ...off, ...both }), { ...off, ...both });
  assert.deepEqual(readFeatureCounts({ ...on, ask: true, askFor: ['pay'] }), {
    ...on,
    ask: true,
    askFor: ['pay'],
  });
  // Never about these counts while they are on.
  assert.equal(readFeatureCounts({ ...on, ...both }).ask, false);
  assert.deepEqual(readFeatureCounts({ ...on, ...both }).askFor, []);
  assert.equal(
    readFeatureCounts({ ...off, available: false, ...both }).ask,
    false,
  );
  assert.equal(
    readFeatureCounts({ ...off, ask: 'yes', askFor: ['pay'] }).ask,
    false,
  );
  assert.equal(readFeatureCounts({ ...off, ask: true }).ask, false); // about nothing
  assert.deepEqual(
    readFeatureCounts({ ...off, ask: true, askFor: ['pay', 'x', 'pay'] })
      .askFor,
    ['pay'],
  );
  const { ask: _, askFor: __, ...noAsk } = off;
  assert.deepEqual(readFeatureCounts(noAsk), off);
  for (const bad of [
    null,
    [],
    {},
    { counting: true },
    { ...on, counting: 1 },
    { ...on, on: 'yes' },
  ])
    assert.equal(readFeatureCounts(bad), null);
});

test('requests go to the Mac’s own API with their action header, never to the website', async () => {
  const calls = [];
  const fetcher = async (url, init) => {
    calls.push({ url, init });
    return new Response(JSON.stringify(on), { status: 200 });
  };
  const reply = await sendFeatureCounts(
    { action: 'count', counts: { 'screen.more': 2 } },
    AbortSignal.timeout(1000),
    { fetcher, keepalive: true },
  );
  assert.deepEqual(reply, { view: on, macOnly: false });
  assert.equal(calls[0].url, '/api/feature-counts');
  assert.equal(calls[0].init.method, 'POST');
  assert.equal(calls[0].init.keepalive, true);
  assert.deepEqual(calls[0].init.headers, {
    'Content-Type': 'application/json',
    'X-Bloom-Action': 'feature-counts',
  });
  assert.equal(
    calls[0].init.body,
    '{"action":"count","counts":{"screen.more":2}}',
  );
  const refused = async () =>
    new Response(JSON.stringify({ status: 'mac_only' }), { status: 403 });
  assert.deepEqual(
    await sendFeatureCounts({ action: 'set', on: true }, undefined, {
      fetcher: refused,
    }),
    { view: null, macOnly: true },
  );
  // The quiet ask's answer names what it showed.
  await sendFeatureCounts(
    { action: 'answer', on: true, for: ['counts', 'pay'] },
    AbortSignal.timeout(1000),
    { fetcher },
  );
  assert.equal(
    calls[1].init.body,
    '{"action":"answer","on":true,"for":["counts","pay"]}',
  );
  const offline = async () => {
    throw new TypeError('offline');
  };
  assert.deepEqual(
    await sendFeatureCounts({ action: 'set', on: false }, undefined, {
      fetcher: offline,
    }),
    { view: null, macOnly: false },
  );
  assert.equal(
    await readFeatureCountsView(AbortSignal.timeout(1000), offline),
    null,
  );
  for (const file of [
    'lib/feature-counts.ts',
    'lib/feature-events.ts',
    'components/dashboard/feature-counts.tsx',
  ])
    assert.ok(!read(file).includes('bloomformac.com'), file);
});

test('the words: “anonymous usage data”, one line on pooled pay summaries and a link, no card, no list of what is counted', async () => {
  assert.deepEqual(featureCountsCopy, {
    title: 'Share anonymous usage data',
    // The switch's line (Andrew, Oct 7: pay summaries on for anyone who accepted anonymous
    // usage data): what it covers, or that pay summaries are off after an earlier no.
    includesPay: 'Includes pooled pay summaries.',
    payOff: 'Pooled pay summaries are off on this Mac.',
    more: 'Learn more',
    ask: 'Help improve BloomGauge by sharing anonymous usage data?',
    askEstimates:
      'Help improve BloomGauge’s estimates by sharing anonymous usage data?',
    sure: 'Sure',
    noThanks: 'No thanks',
    thanks: 'Thank you, this really helps.',
  });
  assert.equal(
    FEATURE_COUNTS_PRIVACY_URL,
    'https://bloomgauge.io/privacy#feature-counts',
  );
  const { usageDataLine } = await import('./setup-defaults.ts');
  // One sentence, one Agree, for feature counts and pay summaries alike (Andrew, Oct 3 11:48).
  assert.equal(
    usageDataLine,
    'BloomGauge also shares anonymous usage data and pseudonymous detailed usage data to improve the app and its estimates.',
  );
  const usage = read('components/dashboard/usage-sharing.tsx').replace(
    /\s+/g,
    ' ',
  );
  // The usage-sharing invitation's details (beta 56: the About panel that said it too became
  // Privacy's one-line Share beta usage reports row).
  assert.equal(
    usage.split('anonymous usage data (see the privacy notice)').length - 1,
    1,
  );
  // Every user-facing word about it in the app (the code without its comments): plain, no
  // tracking, no list of what is counted.
  const words = (path) =>
    read(path)
      .replace(/\/\*[\s\S]*?\*\//g, '')
      .replace(/^\s*\/\/.*$/gm, '')
      .replace(/\s\/\/ .*$/gm, '');
  const app = [
    ...Object.values(featureCountsCopy),
    usageDataLine,
    words('components/dashboard/feature-counts.tsx'),
    words('components/dashboard/first-launch.tsx'),
    words('components/dashboard/support-diagnostics.tsx'),
    words('components/dashboard/usage-sharing.tsx'),
    words('components/dashboard/pay-sharing.tsx'),
    words('lib/pay-sharing.ts'),
  ].join('\n');
  for (const words of [
    /to make (it|BloomGauge) simpler/i,
    /every (button|move|click)/i,
    /\btrack(ing|ed|s)?\b/i,
    /feature counts/i,
    /screens and (key )?buttons/i,
  ])
    assert.doesNotMatch(app, words);
  for (const text of [
    ...Object.values(featureCountsCopy),
    usageDataLine,
    words('components/dashboard/feature-counts.tsx'),
    developerNote,
  ]) {
    assert.doesNotMatch(text, /open[- ]source|Terminal/i);
    // A Terminal command reads "darkbloom start" (lower case); the note names Darkbloom.
    assert.doesNotMatch(text, /\bdarkbloom [a-z]/);
  }
  // The developer's note: its words, its one retention constant, and only where it belongs.
  assert.equal(USAGE_RETENTION_DAYS, 180);
  assert.equal(
    developerNote,
    'From the developer: this data is anonymous and deleted within 180 days. It helps new Darkbloom and BloomGauge users get better numbers and make better model choices sooner, and improves BloomGauge for everyone already using it. Better data, better results for all.',
  );
  assert.doesNotMatch(developerNote, /\btrack|feature counts|pay summar/i);
  const ask = read('components/dashboard/feature-counts.tsx');
  // The ask has the full note; the switch the short one (Andrew, Oct 30 pass).
  assert.equal(ask.split('{developerNote}').length - 1, 1);
  assert.equal(ask.split('{developerNoteShort}').length - 1, 1);
  assert.doesNotMatch(
    read('components/dashboard/first-launch.tsx'),
    /developerNote|usage-retention/,
  );
  for (const file of fs.readdirSync(new URL('components/dashboard/', root)))
    if (file.endsWith('.tsx'))
      assert.doesNotMatch(
        read('components/dashboard/' + file),
        /deleted (after|within) \d/,
        file,
      );
});

test('wired in: the switch in Settings, Agree on the setup screen; no card, no checkbox', () => {
  // The one-time card is gone everywhere.
  for (const file of fs.readdirSync(new URL('components/dashboard/', root)))
    if (file.endsWith('.tsx'))
      assert.doesNotMatch(
        read('components/dashboard/' + file),
        /FeatureCountsCard|choice: 'shown'/,
        file,
      );
  const page = read('app/page.tsx');
  assert.doesNotMatch(page, /FeatureCountsCard/);
  const setting = read('components/dashboard/feature-counts.tsx');
  assert.doesNotMatch(setting, /FeatureCountsCard|action: 'card'|'shown'/);
  // One switch for both parts (lib/usage-data.ts): on while either is on.
  assert.match(setting, /setUsageData\(on, value\)/);
  assert.match(setting, /checked=\{value\.on\}/);
  assert.match(
    setting,
    /\{value\.payOff\s*\? featureCountsCopy\.payOff\s*: featureCountsCopy\.includesPay\}\{' '\}\s*<a/,
  );
  assert.match(setting, /href=\{FEATURE_COUNTS_PRIVACY_URL\}/);
  assert.match(
    setting,
    /<small className="usage-data-note">\{developerNoteShort\}<\/small>/,
  );
  assert.match(
    read('lib/usage-data.ts'),
    /Turn this on in BloomGauge on your Mac\./,
  );
  // Beta 56: every data switch on More › Settings › Privacy, this one first (lib/privacy.ts).
  assert.match(
    read('components/dashboard/settings-screen.tsx'),
    /<PrivacySettings \/>/,
  );
  assert.match(
    read('components/dashboard/privacy-settings.tsx'),
    /<div className="privacy-rows">\s*<FeatureCountsSetting \/>\s*<ActivitySharingSetting \/>\s*<SetupCountsSetting \/>/,
  );
  for (const file of [
    'components/dashboard/support-diagnostics.tsx',
    'components/dashboard/help-screen.tsx',
    'components/dashboard/about-bloom.tsx',
  ])
    assert.doesNotMatch(
      read(file),
      /<SetupCountsSetting \/>|<FeatureCountsSetting \/>|<BetaUsageSetting \/>/,
      file,
    );
  // The setup screen: no line or checkbox of its own, no request of its own; one sentence in
  // the consent line by the Agree button, whose press the collector records.
  const setup = read('components/dashboard/first-launch.tsx');
  assert.doesNotMatch(
    setup,
    /feature-counts|featureCounts|FeatureCounts|featuresTicked|sendFeatureCounts/,
  );
  // A test build (native/installation.py test_build) shares none: the sentence is left out.
  assert.match(
    setup,
    /<p className="setup-consent-line">\s*\{consentFor\(managerOn\)\} \{!data\.testBuild && usageDataLine\}\{' '\}\s*<a\s+className="text-link"\s+href=\{SETUP_PRIVACY_URL\}/,
  );
  assert.match(setup, /\n  testBuild\?: boolean;\n/);
  // A test build: Privacy's Share beta usage reports row says it's off, and its switch can't
  // turn it on.
  const beta = read('components/dashboard/usage-sharing.tsx');
  assert.match(
    beta,
    /\) : status\?\.testBuild \? \(\s*<small>Off in test builds: nothing is shared\.<\/small>\s*\) : null\}/,
  );
  assert.match(beta, /!!status\.testBuild \|\|/);
  assert.match(beta, /disabled=\{saving \|\| locked\}/);
  // Usage sharing changing on this page makes the counter ask the Mac at once.
  assert.equal(USAGE_CHOICE_EVENT, 'bloom-usage-choice-changed');
  assert.match(
    read('components/dashboard/usage-sharing.tsx'),
    /const changedEvent = USAGE_CHOICE_EVENT;/,
  );
  assert.match(
    read('lib/feature-counts.ts'),
    /window\.addEventListener\(USAGE_CHOICE_EVENT, \(\) => void counter\.refresh\(\)\);/,
  );
  // The app opens the Learn more link in the browser: this one anchor, exactly.
  assert.match(
    read('native/App.swift'),
    /\(url\.path == "\/privacy" && url\.fragment == "feature-counts"\)/,
  );
});

test('the tasks start and finish where the spec says', () => {
  const manual = read('components/dashboard/manual-model.tsx');
  assert.doesNotMatch(manual, /countConfirmed|startFeatureTask/);
  const control = read('components/dashboard/optimizer-control.tsx');
  // 1.61: the Manual (pin) picker that started pin_model is gone; nothing starts it now.
  assert.doesNotMatch(control, /startFeatureTask/);
  const mac = read('components/dashboard/add-another-mac.tsx');
  assert.match(
    mac,
    /countFeature\('action\.add_mac_opened'\);\s*startFeatureTask\('add_mac'\);/,
  );
  assert.equal((mac.match(/finishFeatureTask\('add_mac'\)/g) ?? []).length, 3);
  const report = read('components/dashboard/support-reporting.tsx');
  assert.match(
    report,
    /setOpen\(true\);\s*startFeatureTask\('report_problem'\);/,
  );
  assert.match(
    report,
    /finishFeatureTask\('report_problem'\);\s*setPhase\('sent'\);/,
  );
  assert.match(
    read('lib/feature-counts.ts'),
    /if \(id === 'why'\) counter\.taskStart\('why_not_earning'\);/,
  );
  const why = 'components/dashboard/guardian-why.tsx';
  if (fs.existsSync(new URL(why, root)))
    assert.match(read(why), /finishFeatureTask\('why_not_earning'\)/);
  // Every action on the list is counted somewhere in the page.
  const sources = [...fs.readdirSync(new URL('components/dashboard/', root))]
    .filter((f) => f.endsWith('.tsx'))
    .map((f) => read('components/dashboard/' + f))
    .join('\n');
  // 1.61 took the Switch and Try-for-N-hours buttons (the model picker) out of Control › Now;
  // these two have no emitter left but stay on the list so the counts' schema does not change.
  const retired = ['action.model_switch', 'action.model_trial'];
  for (const action of featureActions.filter((a) => !retired.includes(a)))
    assert.ok(
      sources.includes(`'${action}'`) || sources.includes(`"${action}"`),
      action,
    );
});

test('the Guide points to Privacy for every switch; no payload, no list of what is counted', async () => {
  const { guideSections } = await import('./guide-content.ts');
  // Beta 56: the Guide's own section went; the switch, its Learn more link and the developer's
  // note are Privacy's first row (lib/privacy.ts).
  assert.equal(
    guideSections.find((s) => s.id === 'feature-counts'),
    undefined,
  );
  assert.equal(
    guideSections.find((s) => s.id === 'start').note,
    'Every data switch is in More → Settings → Privacy.',
  );
  const all = JSON.stringify(guideSections);
  assert.doesNotMatch(
    all,
    /"version"|screen\.|action\.|task\.|clicks|buttons|feature counts/i,
  );
  assert.match(read('components/dashboard/guide.tsx'), /\{section\.link && \(/);
});

test('the quiet ask on an updated Mac: on Overview, one small line, Sure or No thanks', () => {
  const page = read('app/page.tsx');
  assert.match(
    page,
    /<UsageInvitation[\s\S]*?\/>\s*\{\/\*[^*]*\*\/\}\s*<UsageDataAsk\s+active=\{navigation\.screen === 'overview' && !paused\}\s+earning=\{earning\}\s*\/>\s*\{\/\*[^*]*\*\/\}\s*<EarnMoreCard/,
  );
  const ask = read('components/dashboard/feature-counts.tsx');
  const body = ask.slice(ask.indexOf('export function UsageDataAsk'));
  // The Mac says when (its turn in line, no choice yet, never the phone); the page adds the
  // other one-time cards' rules and takes its one-at-a-time turn.
  // It keeps its turn while it thanks.
  assert.match(
    body,
    /const wanted =\s*thanking \|\|\s*\(watching && settled && !!view\?\.ask && otherCards === 0 && prompt === null\);/,
  );
  assert.match(body, /useOneTimeTurn\('usage-data-ask', wanted\)/);
  assert.match(
    body,
    /const watching = active && earning && pageVisible && !answered;/,
  );
  // Sure turns on what it asked about, No thanks turns it off; nothing else is sent.
  assert.match(body, /onClick=\{\(\) => answer\(true\)\}/);
  assert.match(body, /onClick=\{\(\) => answer\(false\)\}/);
  assert.match(
    body,
    /sendFeatureCounts\(\{ action: 'answer', on, for: view\.askFor \}\)/,
  );
  assert.match(body, /href=\{FEATURE_COUNTS_PRIVACY_URL\}/);
  // Both, or pay summaries alone: the estimates.
  assert.match(
    body,
    /const question = view\.askFor\.includes\('counts'\)\s*\? featureCountsCopy\.ask\s*: featureCountsCopy\.askEstimates;/,
  );
  assert.match(body, /\{question\}\{' '\}/);
  assert.match(body, /\{featureCountsCopy\.sure\}/);
  assert.match(body, /\{featureCountsCopy\.noThanks\}/);
  // The developer's note under it; after Sure only (never No thanks), a thank-you in its place,
  // once in this browser, for a few seconds.
  assert.match(
    body,
    /<small className="usage-data-note">\{developerNote\}<\/small>/,
  );
  // Only once the Mac saved the answer (final review of beta 52): never before the POST
  // returns, never when it failed (the ask may show again then).
  assert.doesNotMatch(body, /setAnswered\(true\);\s*if \(on\) thank\(\);/);
  assert.match(
    body,
    /setAnswered\(true\);\s*void sendFeatureCounts\(\{ action: 'answer', on, for: view\.askFor \}\)\.then\(\s*\(\{ view: next \}\) => \{\s*if \(!next\) \{\s*setAnswered\(false\);[^}]*return;\s*\}\s*applyFeatureCountsView\(next\);\s*(\/\/[^\n]*\n\s*)?if \(on\) thank\(\);\s*\},/,
  );
  assert.equal(body.split('thank()').length - 1, 1);
  assert.match(
    body,
    /if \(thanking\)\s*return \(\s*<section\s+className="add-mac-card usage-data-ask usage-data-thanks"\s+role="status"\s*>\s*<Check size=\{18\} aria-hidden="true" \/>\s*<p>\{featureCountsCopy\.thanks\}<\/p>/,
  );
  const setting = ask.slice(0, ask.indexOf('export function UsageDataAsk'));
  assert.match(setting, /if \(on && next\.on && !refused\) thank\(\);/);
  assert.match(
    setting,
    /\{thanking && \(\s*<small className="usage-data-thanks" role="status">/,
  );
  assert.match(ask, /if \(claimThanks\(\)\) setThanking\(true\);/);
  assert.match(
    ask,
    /window\.setTimeout\(\(\) => setThanking\(false\), THANKS_MS\)/,
  );
  // A small line, styled as the other one-time cards: no dialog.
  assert.match(body, /className="add-mac-card usage-data-ask"/);
  assert.doesNotMatch(body, /Dialog|modal/i);
  // Learn more stays inline in its sentence (here and under the switch).
  assert.match(
    read('app/globals.css'),
    /\.support-auto-setting small \.text-link,\s*\.usage-data-ask \.text-link \{\s*display: inline-flex;/,
  );
  // In the Mac's line of one-time cards, ahead of the star and Add another Mac cards (Andrew,
  // Oct 7, on pay summaries: "fix the other cards from blocking it").
  assert.match(
    read('native/one_time_cards.py'),
    /ORDER = \('earn_more_card', 'activity_sharing', 'feature_counts_ask', 'star_prompt', 'add_another_mac'\)/,
  );
});
