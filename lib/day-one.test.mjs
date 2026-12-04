// The day-one card (Oct 21: a new user asked why BloomGauge isn't loading prior earnings; the
// answer on day one is what Macs like this one are paid). Its range from the network view's
// hourly series, the rules that hide it, its words, and where it is wired in. No app, no network.
import assert from 'node:assert/strict';
import fs from 'node:fs';
import test from 'node:test';
import { fileURLToPath, pathToFileURL } from 'node:url';

// Days are the person's own local calendar days.
process.env.TZ = 'America/Chicago';

const project = fileURLToPath(new URL('../', import.meta.url));
const load = (file) => import(pathToFileURL(project + file).href);
const read = (file) =>
  fs.readFileSync(new URL('../' + file, import.meta.url), 'utf8');
const lib = await load('lib/day-one.ts');

// A local time in Unix seconds (October 2026, Chicago).
const at = (day, hour = 12, minute = 0) =>
  new Date(2026, 9, day, hour, minute).getTime() / 1000;
const start = at(1, 0); // the view's first hour: Oct 1, 00:00 local
const now = at(8, 15); // Oct 8, 3 PM: Oct 1 to 7 complete, Oct 8 in progress
const HOURS = 8 * 24;

/** A view whose model pays `dollars(dayIndex)` per hour, every hour, with `macs` Macs. */
function view(options = {}) {
  const {
    dollars = (day) => 0.02 + day * 0.01,
    macs = 9,
    method = 'loaded',
    model = {},
    top = {},
  } = options;
  const series = (f) => Array.from({ length: HOURS }, (_, i) => f(i));
  return {
    status: 'ok',
    start,
    currentModel: 'gemma-4-26b-qat-4bit',
    models: [
      {
        id: 'gemma-4-26b-qat-4bit',
        fits: true,
        priced: true,
        fallback: false,
        standIn: false,
        usdH: series((i) => dollars(Math.floor(i / 24))),
        macs: series(() => macs),
        method: series(() => method),
        ...model,
      },
    ],
    ...top,
  };
}

test('a week of loaded days gives the range in cents per hour, one tick per complete day', () => {
  const r = lib.dayOneRange(view(), now);
  assert.equal(r.ticks.length, 7); // Oct 1 to 7; the 8th is in progress
  assert.deepEqual(
    r.ticks.map((t) => Math.round(t)),
    [2, 3, 4, 5, 6, 7, 8],
  );
  assert.ok(Math.abs(r.lo - 2) < 1e-9 && Math.abs(r.hi - 8) < 1e-9);
  assert.equal(lib.rangeText(r.lo, r.hi), '2 to 8 ¢/h');
  assert.equal(r.label, 'Gemma 4 26B');
  assert.equal(r.rough, false);
  assert.equal(lib.metaText(r), 'Gemma 4 26B · last week · 9 Macs');
});

test('the Macs behind it read as a range when they change', () => {
  const v = view();
  v.models[0].macs = v.models[0].macs.map((_, i) => (i % 2 ? 11 : 8));
  const r = lib.dayOneRange(v, now);
  assert.equal(lib.metaText(r), 'Gemma 4 26B · last week · 8 to 11 Macs');
});

test('range words: alike days say about, under a cent says so', () => {
  assert.equal(lib.rangeText(3.6, 4.4), 'about 4 ¢/h');
  assert.equal(lib.rangeText(0.1, 0.4), 'under 1 ¢/h');
  assert.equal(lib.rangeText(0.4, 3.2), '0 to 3 ¢/h');
});

test('only hours counted the loaded way count', () => {
  assert.equal(lib.dayOneRange(view({ method: 'legacy' }), now), null);
  assert.equal(lib.dayOneRange(view({ method: null }), now), null);
  // Half the hours loaded: 12 of 24 still count a day; fewer do not.
  const v = view();
  v.models[0].method = v.models[0].method.map((_, i) =>
    i % 24 < 12 ? 'loaded' : 'legacy',
  );
  assert.equal(lib.dayOneRange(v, now).ticks.length, 7);
  v.models[0].method = v.models[0].method.map((_, i) =>
    i % 24 < 11 ? 'loaded' : 'legacy',
  );
  assert.equal(lib.dayOneRange(v, now), null);
});

test('under four days, nothing shows', () => {
  const early = at(4, 15); // Oct 1 to 3 complete
  assert.equal(lib.dayOneRange(view(), early), null);
  assert.ok(lib.dayOneRange(view(), at(5, 15))); // four complete days
});

test('hours with under three Macs or no number do not count', () => {
  assert.equal(lib.dayOneRange(view({ macs: 2 }), now), null);
  const v = view();
  v.models[0].usdH = v.models[0].usdH.map(() => null);
  assert.equal(lib.dayOneRange(v, now), null);
});

test('only this Mac’s exact class with its own price on the model it serves', () => {
  assert.equal(lib.dayOneRange(view({ model: { fallback: true } }), now), null);
  assert.equal(lib.dayOneRange(view({ model: { standIn: true } }), now), null);
  assert.equal(lib.dayOneRange(view({ model: { priced: false } }), now), null);
  assert.equal(lib.dayOneRange(view({ model: { fits: false } }), now), null);
  assert.equal(
    lib.dayOneRange(view({ top: { currentModel: null } }), now),
    null,
  );
  assert.equal(
    lib.dayOneRange(view({ top: { currentModel: 'other-model' } }), now),
    null,
  );
  assert.equal(
    lib.dayOneRange(view({ top: { status: 'waiting' } }), now),
    null,
  );
  assert.equal(lib.dayOneRange(null, now), null);
  assert.equal(lib.dayOneRange({}, now), null);
  assert.equal(lib.dayOneRange('x', now), null);
});

test('a model the list price is not checked on is marked Rough', () => {
  for (const id of ['gemma-4-26b-qat-4bit', 'gpt-oss-20b'])
    assert.equal(
      lib.dayOneRange(view({ model: { id }, top: { currentModel: id } }), now)
        .rough,
      false,
    );
  const id = 'mlx-community/Qwen3.5-9B-4bit';
  const r = lib.dayOneRange(
    view({ model: { id }, top: { currentModel: id } }),
    now,
  );
  assert.equal(r.rough, true);
});

test('malformed series are left alone, never NaN', () => {
  const v = view();
  v.models[0].usdH = v.models[0].usdH.map((x, i) => (i % 5 ? x : 'bad'));
  const r = lib.dayOneRange(v, now);
  for (const t of r.ticks) assert.ok(Number.isFinite(t));
  const w = view();
  w.models[0].macs = 'x';
  assert.equal(lib.dayOneRange(w, now), null);
});

test('ticks are never a sliver and never above the tallest day', () => {
  assert.equal(lib.tickHeight(8, 8), 1);
  assert.equal(lib.tickHeight(0, 8), 0.12);
  assert.equal(lib.tickHeight(4, 8), 0.5);
  assert.equal(lib.tickHeight(1, 0), 0.12);
});

test('the card is there on days 1 to 8 of the recorded history, gone on day 9', () => {
  const v = view();
  const first = at(1, 9);
  assert.equal(
    lib.dayOneView({ historyStart: first, view: v, now: at(8, 15) }).day,
    8,
  );
  // Day 9: gone, though the range would still read.
  const later = at(9, 15);
  assert.equal(
    lib.dayOneView({ historyStart: first, view: v, now: later }),
    null,
  );
  assert.equal(lib.dayOneView({ historyStart: null, view: v, now }), null);
  // The history started Oct 5: day 4 on Oct 8.
  assert.equal(lib.dayOneView({ historyStart: at(5, 9), view: v, now }).day, 4);
});

test('its words and its place', () => {
  assert.equal(lib.dayOneText.title, 'Macs like yours');
  assert.match(lib.dayOneText.info, /Estimate at list price/);
  assert.match(lib.dayOneText.info, /Not a promise/);
  assert.match(lib.dayOneText.info, /idle time included/);
  const page = read('app/page.tsx');
  assert.match(
    page,
    /<DayOneCard[\s\S]*?now=\{now\}[\s\S]*?\/>\s*<ReleaseNotesNotice \/>/,
  );
  const card = read('components/dashboard/day-one-card.tsx');
  // Not an attention card; not while Darkbloom's setup is on screen; only with fresh readings.
  assert.doesNotMatch(card, /useOverviewCard|useOneTimeTurn/);
  assert.match(
    card,
    /const wanted = active && connected && !settingUp && !hidden;/,
  );
  // It shares the one network view request and sends nothing of its own.
  for (const source of [
    card,
    read('lib/day-one.ts'),
    read('components/dashboard/use-network-view-raw.ts'),
  ])
    assert.doesNotMatch(
      source,
      /\bfetch\(|XMLHttpRequest|sendBeacon|WebSocket|countFeature|navigator\./,
    );
  assert.match(
    read('components/dashboard/use-network-view-raw.ts'),
    /sharedGet\(\s*'\/api\/network\/view'/,
  );
});
