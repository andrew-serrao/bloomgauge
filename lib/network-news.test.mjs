import assert from 'node:assert/strict';
import test from 'node:test';
import fs from 'node:fs';
import { registerHooks } from 'node:module';

// Node's test runner needs the bundler's extensionless TS resolution.
registerHooks({
  resolve(specifier, context, next) {
    return next(
      specifier === './model-label' ||
        specifier === './optimizer-manager' ||
        specifier === './network-demand'
        ? `${specifier}.ts`
        : specifier,
      context,
    );
  },
});
const {
  modelsNotInCatalog,
  newsLines,
  newsSummary,
  pushText,
  validNetworkNews,
} = await import('./network-news.ts');
const read = (relative) =>
  fs.readFileSync(new URL(relative, import.meta.url), 'utf8');

const now = 1_790_600_000;
const push = {
  enabled: false,
  mutedUntil: null,
  lastSentAt: null,
  perDay: 1,
  available: true,
};
const item = (kind, model, extra = {}) => ({
  at: now - 3600,
  kind,
  model,
  here: null,
  current: false,
  ...extra,
});
const news = (items, extra = {}) => ({
  schema: 1,
  at: now,
  watchingSince: now - 86400,
  items,
  push,
  ...extra,
});

test('validates the backend view strictly', () => {
  assert.equal(validNetworkNews(news([])), true);
  assert.equal(
    validNetworkNews(
      news([
        item('new', 'nvidia-nemotron-3.5-lightning', {
          warm: 12,
          usdPerHour: 0.08,
          returned: false,
          source: 'cell',
        }),
        item('left', 'qwen3.8-flash-next', { here: 'offered', macs: 6 }),
        item('collapse', 'gpt-oss-20b', { before: 124.5, after: 53 }),
      ]),
    ),
    true,
  );
  for (const bad of [
    null,
    [],
    { ...news([]), schema: 2 },
    { ...news([]), push: null },
    { ...news([]), push: { ...push, enabled: 'yes' } },
    news([item('renamed', 'x')]),
    news([item('left', 'x', { here: 'maybe' })]),
    news([item('new', '')]),
    news([item('new', 'x', { usdPerHour: 'lots' })]),
    news([item('new', 'x', { warm: Infinity })]),
  ])
    assert.equal(validNetworkNews(bad), false, JSON.stringify(bad));
});

test('the Optimizer tab and the news share the not-in-catalog check', () => {
  const catalog = [{ id: 'gemma-4-26b-qat-4bit' }, { id: 'gpt-oss-20b' }];
  assert.deepEqual(
    modelsNotInCatalog(
      ['gemma-4-26b-qat-4bit', 'org/prefetched-x', 7, '', 'qwen3.8-flash-next'],
      catalog,
    ),
    ['org/prefetched-x', 'qwen3.8-flash-next'],
  );
  assert.deepEqual(modelsNotInCatalog(undefined, catalog), []);
  assert.deepEqual(modelsNotInCatalog(['a'], undefined), ['a']);
  const tab = read('../components/dashboard/optimizer-tab.tsx');
  assert.match(
    tab,
    /modelsNotInCatalog\(\s*data\?\.reporting\?\.models,\s*data\?\.models,?\s*\)/,
  );
  assert.match(
    tab,
    /<NetworkNews\s+offeredNotInCatalog=\{offeredNotInCatalog\}/,
  );
  // One implementation: the old inline filter is gone.
  assert.doesNotMatch(tab, /reporting\?\.models \?\? \[\]\)\.filter/);
});

test("a new model reads as one line with Macs and the Manager's ¢/h, tagged with its source", () => {
  const expected = new Map([
    [
      'nvidia-nemotron-3.5-lightning',
      { usdPerHour: 0.084, tier: 'class', paid: false },
    ],
  ]);
  const [line] = newsLines(
    news([
      item('new', 'nvidia-nemotron-3.5-lightning', {
        warm: 12,
        macs: 20,
        demand: 3,
        // The rate the line was written with is a second estimate: never shown (Andrew Oct 29).
        usdPerHour: 0.5,
        current: true,
      }),
    ]),
    { expected },
  );
  assert.equal(
    line.title,
    'New model on the network: Nvidia Nemotron 3.5 Lightning',
  );
  assert.deepEqual(line.facts, [
    '12 Macs serving',
    "≈8.4¢/h here, the Manager's estimate",
    '3 requests in flight',
  ]);
  assert.equal(line.source.tier, 'class');
  assert.equal(line.flag, null);
  const [early] = newsLines(
    news([item('new', 'ternary-bonsai-2-27b', { serving: 1, returned: true })]),
    { names: { 'ternary-bonsai-2-27b': 'Ternary Bonsai 27B' } },
  );
  assert.equal(early.title, 'Back on the network: Ternary Bonsai 27B');
  assert.deepEqual(early.facts, ['1 Mac serving', 'no ¢/h estimate yet']);
  assert.equal(early.source, null);
});

test('a dropped model still on this Mac is flagged in plain words, with no command', () => {
  const lines = newsLines(
    news([
      item('left', 'qwen3.8-flash-next', { here: 'offered', macs: 6 }),
      item('left', 'qwen3-vl-30b-a3b-instruct', {
        here: 'downloaded',
        macs: 111,
      }),
      item('left', 'old-model', { macs: 9 }),
    ]),
  );
  assert.equal(lines[0].title, 'Left Darkbloom’s catalog: Qwen 3.8 Flash Next');
  assert.deepEqual(lines[0].facts, ['it had 6 Macs']);
  assert.match(lines[0].flag.text, /still offers it/);
  assert.match(lines[1].flag.text, /still downloaded/);
  // Andrew, Oct 1: no Terminal commands for users, and no deleting models.
  for (const line of lines.slice(0, 2)) {
    assert.deepEqual(Object.keys(line.flag), ['text']);
    assert.doesNotMatch(
      line.flag.text,
      /darkbloom |Terminal|[Rr]emove|free the space/,
    );
  }
  assert.equal(lines[2].flag, null);
  assert.equal(
    newsSummary(news([]), lines, now),
    '2 dropped models still on this Mac',
  );
});

test("the provider's own offer flags a drop the backend didn't catch", () => {
  const view = news([
    item('new', 'old-model', { at: now - 60, warm: 4 }),
    item('left', 'old-model', { at: now - 7200, macs: 9 }),
    item('left', 'gone', { macs: 9 }),
  ]);
  const lines = newsLines(view, { offeredNotInCatalog: ['gone', 'old-model'] });
  // 'old-model' came back: its older 'left' row is history, not a warning.
  assert.deepEqual(
    lines.map((l) => [l.kind, !!l.flag]),
    [
      ['new', false],
      ['left', false],
      ['left', true],
    ],
  );
  assert.match(lines[2].flag.text, /still offers it/);
});

test('capacity swings and the summary line', () => {
  const lines = newsLines(
    news([
      item('surge', 'gpt-oss-20b', { at: now - 60, before: 46, after: 93.4 }),
      item('collapse', 'qwen3-vl-30b-a3b-instruct', {
        at: now - 10 * 86400,
        before: 1234,
        after: 612,
      }),
    ]),
  );
  assert.equal(lines[0].title, 'More Macs serving GPT-OSS 20B');
  // The title says more or fewer; the facts keep the numbers (copy cut, Oct 8).
  assert.deepEqual(lines[0].facts, ['46 → 93 Macs serving it in 15 min']);
  assert.equal(lines[1].title, 'Fewer Macs serving Qwen 3 VL 30B A3B Instruct');
  assert.equal(lines[1].facts[0], '1,234 → 612 Macs serving it in 15 min');
  // The count and the window are the list's own: both lines, since the older one's day.
  const tenDays = new Date((now - 10 * 86400) * 1000).toLocaleDateString([], {
    month: 'short',
    day: 'numeric',
  });
  assert.equal(newsSummary(news([]), lines, now), `2 changes since ${tenDays}`);
  assert.equal(
    newsSummary(news([]), lines.slice(1), now),
    `1 change since ${tenDays}`,
  );
  // Only today's: "today".
  assert.equal(newsSummary(news([]), lines.slice(0, 1), now), '1 change today');
  assert.equal(newsSummary(news([]), [], now), 'No changes');
  assert.equal(
    newsSummary(news([], { watchingSince: null }), [], now),
    'Starting to watch the network',
  );
  assert.equal(newsSummary(null, [], now), 'Not available yet');
  assert.deepEqual(newsLines(null), []);
});

test('the summary counts every line it lists (UI review: "4 changes this week" over 5 lines)', () => {
  // Five lines from Sep 28-30 seen on Oct 6: one fell just outside the old 7-day count.
  const at = (daysAgo) => now - daysAgo * 86400;
  const lines = newsLines(
    news([
      item('new', 'a', { at: at(6), warm: 4 }),
      item('new', 'b', { at: at(6.5), warm: 4 }),
      item('surge', 'c', { at: at(6.8), before: 10, after: 30 }),
      item('collapse', 'd', { at: at(6.9), before: 30, after: 10 }),
      item('left', 'e', { at: at(7.2), macs: 3 }),
    ]),
  );
  assert.equal(lines.length, 5);
  const oldest = new Date(at(7.2) * 1000).toLocaleDateString([], {
    month: 'short',
    day: 'numeric',
  });
  assert.equal(newsSummary(news([]), lines, now), `5 changes since ${oldest}`);
  assert.doesNotMatch(
    newsSummary(news([]), lines, now),
    /this week|this month/,
  );
});

test('the phone notice is off by default, once a day, and can be muted', () => {
  // What the notice is (a new model paying as much as yours) is its row's line in More ›
  // Settings › Notifications, and "at most one a day" the line under it once on (redesign pass
  // 2: the row's Phone switch turns it on).
  assert.equal(pushText(push, now), 'Off.');
  assert.match(
    pushText({ ...push, enabled: true }, now),
    /^On · at most one a day/,
  );
  assert.match(
    read('../lib/notification-settings.ts'),
    /case 'networkNews':\s*return 'Ones that pay as much as yours';/,
  );
  assert.match(
    pushText({ ...push, enabled: true, mutedUntil: now + 7 * 86400 }, now),
    /^Muted until /,
  );
  assert.match(
    pushText({ ...push, enabled: true, mutedUntil: now - 1 }, now),
    /^On ·/,
  );
});

test('the panel polls the news, posts with its action header and uses tokens only', () => {
  const panel = read('../components/dashboard/network-news.tsx');
  assert.match(panel, /'\/api\/network\/news'/);
  assert.match(panel, /'X-Bloom-Action': 'network-news'/);
  assert.match(panel, /intervalMs: 60000/);
  // On and off is the Notifications row's Phone switch (native/notify_settings.py keeps the
  // catalog's push in step), so the panel only mutes and unmutes.
  assert.doesNotMatch(panel, /action: 'push'/);
  assert.match(panel, /action: muted \? 'unmute' : 'mute'/);
  const css = read('../app/globals.css');
  const block = css.slice(
    css.indexOf('/* Network news'),
    css.indexOf('.network-news-push .optimizer'),
  );
  assert.ok(block.length > 100);
  assert.doesNotMatch(block, /#[0-9a-f]{3,8}\b/i);
});

test('a model Darkbloom says needs machines reads as facts, counted apart from changes', () => {
  const need = item('need', 'openai/gpt-oss-20b', {
    needHours: 8,
    needOf: 12,
    turnedAway: 0.043,
    reason: 'no_free_machine',
    machines: 3.2,
    busy: 0.71,
  });
  const [line] = newsLines(news([need]));
  assert.equal(line.title, 'Darkbloom says it needs machines: GPT-OSS 20B');
  assert.deepEqual(line.facts, [
    'short in 8 of the last 12 hours',
    '4.3% of requests turned away (no free machine)',
    '3.2 machines, 71% busy',
  ]);
  assert.equal(line.flag, null);
  assert.equal(validNetworkNews(news([need])), true);
  assert.equal(
    validNetworkNews(news([item('need', 'gpt-oss-20b', { reason: 'bogus' })])),
    false,
  );
  assert.equal(
    validNetworkNews(news([item('need', 'gpt-oss-20b', { busy: 'high' })])),
    false,
  );
  // On its own it is no "change"; beside one it is added to the line.
  assert.equal(
    newsSummary(news([]), newsLines(news([need])), now),
    '1 model short of machines',
  );
  const both = newsLines(
    news([need, item('surge', 'x', { before: 5, after: 11 })]),
  );
  assert.equal(
    newsSummary(news([]), both, now),
    '1 change today · 1 model short of machines',
  );
  // It never turns an older "left" line for the same model into history.
  const left = newsLines(
    news([need, item('left', 'openai/gpt-oss-20b', { here: 'offered' })]),
  );
  assert.equal(left[1].flag !== null, true);
});

test('a build Darkbloom moved its model off is flagged, and leads the summary', () => {
  const moved = item('moved', 'gemma-4-26b-qat-4bit', {
    to: 'gemma-4-26b-qat2',
    here: 'offered',
    current: true,
  });
  const dropped = item('left', 'gpt-oss-20b', { here: 'offered' });
  assert.equal(validNetworkNews(news([moved])), true);
  const lines = newsLines(news([moved, dropped]));
  assert.equal(lines[0].title, 'Darkbloom moved Gemma 4 26B to a new build');
  assert.deepEqual(lines[0].facts, [
    'new build: gemma-4-26b-qat2',
    'this Mac: gemma-4-26b-qat-4bit',
  ]);
  assert.match(
    lines[0].flag.text,
    /old build.*Pick this model again in Darkbloom/,
  );
  assert.doesNotMatch(lines[0].flag.text, /Terminal|darkbloom switch/);
  assert.equal(
    newsSummary(news([moved, dropped]), lines, 1_790_000_000),
    '1 model moved to a new build',
  );
  // Without the build to move to, or with one on another kind of line, the list is refused.
  assert.equal(
    validNetworkNews(news([item('moved', 'gemma-4-26b-qat-4bit')])),
    false,
  );
  assert.equal(
    validNetworkNews(news([item('moved', 'gemma-4-26b-qat-4bit', { to: '' })])),
    false,
  );
  assert.equal(
    validNetworkNews(news([item('left', 'gpt-oss-20b', { to: 'x' })])),
    false,
  );
});
