import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import {
  DARKBLOOM_SHARED_JOBS,
  historyStartNote,
  historyStartText,
  historyStartDetail,
  recordedHistory,
  windowLabel,
} from './history-start.ts';

// Slack, Oct 1: "unable to capture longer term data (> a few hours) on initial opening".
// A busy Mac's first sync: Darkbloom's newest 1,000 earnings span 06:31 to 08:31.
const H = 3600,
  six = Date.UTC(2026, 9, 1, 6) / 1000,
  start = six + 31 * 60,
  synced = six + 2 * H + 31 * 60;
const hour = (at, jobs, base = 0) => ({
  at,
  usd: jobs * 0.001,
  jobs,
  categories: {},
  categoryJobs: { gemma: jobs, ...(base ? { base_reward: base } : {}) },
});
const firstSync = [
  hour(six, 236, 6),
  hour(six + H, 488, 12),
  hour(six + 2 * H, 252, 6),
];
const day = (now) => ({ start: now - 86400, end: now });
const iso = (at) => new Date(at * 1000).toISOString();

test('first sync: about 2 hours of history, counting base rewards toward the 1,000', () => {
  const history = recordedHistory(firstSync, start, synced);
  assert.equal(history.recorded, DARKBLOOM_SHARED_JOBS);
  assert.equal(history.start, start);
  assert.ok(Math.abs(history.windowHours - 2) < 0.01, history.windowHours);
  assert.equal(windowLabel(history.windowHours), 'about the last 2 hours');
});

test('a 24-hour chart says why it starts at 06:31, with Darkbloom’s window', () => {
  const history = recordedHistory(firstSync, start, synced);
  const note = historyStartNote({
    history,
    range: day(synced),
    lifetimeJobs: 48210,
  });
  assert.deepEqual(note, { start, windowHours: history.windowHours });
  assert.equal(historyStartText(note, iso), 'Since 2026-10-01T06:31:00.000Z');
  assert.equal(
    historyStartDetail(note),
    'Darkbloom shares only your latest 1,000 jobs (about the last 2 hours), so older history isn’t available. Lifetime totals are complete.',
  );
  // "All history" and longer presets too.
  for (const range of [
    { start: 0, end: synced },
    { start: synced - 7 * 86400, end: synced },
  ])
    assert.ok(historyStartNote({ history, range, lifetimeJobs: 48210 }));
});

test('hidden when the history covers the range, and once it fills in', () => {
  const history = recordedHistory(firstSync, start, synced);
  const at = (now, range = day(now)) =>
    historyStartNote({ history, range, lifetimeJobs: 48210 });
  // Last hour, last 2 hours: covered from the first sync.
  assert.equal(at(synced, { start: synced - H, end: synced }), null);
  assert.equal(at(synced, { start: synced - 2 * H, end: synced }), null);
  // Last 4 hours: two missing.
  assert.ok(at(synced, { start: synced - 4 * H, end: synced }));
  // A day later, 24 hours are covered (whole boundary hour); 20 hours in, they aren't.
  assert.ok(at(start + 20 * H));
  assert.equal(at(start + 23.5 * H), null);
  assert.equal(at(start + 24 * H), null);
  assert.equal(at(start + 30 * H), null);
});

test('no note when Darkbloom shared everything', () => {
  const history = recordedHistory(firstSync, start, synced);
  const range = day(synced);
  // A newer account: all of its earnings fit in Darkbloom's 1,000.
  for (const lifetimeJobs of [600, 1000])
    assert.equal(historyStartNote({ history, range, lifetimeJobs }), null);
  const small = recordedHistory([hour(six, 400, 12)], six, synced);
  assert.equal(
    historyStartNote({ history: small, range, lifetimeJobs: 412 }),
    null,
  );
  // Darkbloom's lifetime count still loading: the full first page stands in for it.
  assert.ok(historyStartNote({ history, range, lifetimeJobs: null }));
  assert.equal(historyStartNote({ history: small, range }), null);
  // Nothing recorded yet.
  assert.equal(
    historyStartNote({
      history: recordedHistory([], null, synced),
      range,
      lifetimeJobs: 48210,
    }),
    null,
  );
});

test('the window follows this account’s pace; unknown leaves it out', () => {
  // A quieter Mac: 1,000 earnings took about three days.
  const quiet = Array.from({ length: 72 }, (_, i) =>
    hour(six - 72 * H + i * H, 13, 1),
  );
  const slow = recordedHistory(quiet, six - 72 * H, six);
  assert.ok(Math.abs(slow.windowHours - 1000 / 14) < 0.01, slow.windowHours);
  assert.equal(windowLabel(slow.windowHours), 'about the last 3 days');
  // Several Macs on one account: 1,000 earnings in under an hour.
  assert.equal(windowLabel(0.4), 'about the last 25 minutes');
  assert.equal(windowLabel(0.01), 'about the last 5 minutes');
  assert.equal(windowLabel(1.2), 'about the last hour');
  assert.equal(windowLabel(35.4), 'about the last 35 hours');
  // Fewer than 1,000 recorded, though Darkbloom holds older ones: no window to state.
  const partial = recordedHistory([hour(six, 700, 12)], six, synced);
  assert.equal(partial.windowHours, null);
  const note = historyStartNote({
    history: partial,
    range: day(synced),
    lifetimeJobs: 48210,
  });
  assert.match(
    historyStartDetail(note),
    /latest 1,000 jobs, so older history isn’t available/,
  );
});

test('a chart with its own start (the calendar) uses it', () => {
  const history = recordedHistory(firstSync, start, synced);
  const range = { start: synced - 30 * 86400, end: synced };
  const own = start - 5 * 60;
  assert.deepEqual(
    historyStartNote({ history, start: own, range, lifetimeJobs: 48210 }),
    { start: own, windowHours: history.windowHours },
  );
  assert.equal(
    historyStartNote({ history, start: null, range, lifetimeJobs: 48210 }),
    null,
  );
});

test('both earnings charts show the note', () => {
  const read = (path) => readFileSync(new URL(path, import.meta.url), 'utf8');
  const widgets = read('../components/dashboard/widgets.tsx'),
    daily = read('../components/dashboard/daily-earnings.tsx'),
    page = read('../app/page.tsx');
  assert.match(widgets, /<HistoryStartNote note=\{historyNote\} \/>/);
  assert.match(daily, /<HistoryStartNote note=\{historyNote\} \/>/);
  assert.match(daily, /start: data\.historyStart/);
  // Lifetime count from Darkbloom's summary, one hourly ledger for both, wherever they show:
  // Earnings detail's Chart and Days views, and the home's layout (Your earning days, and the
  // Earnings history card added from Edit layout; kept for 1.62), and the Pulse card's copy of
  // Your earning days (1.64: under the Dollars per hour bars).
  assert.equal(page.match(/lifetimeJobs=\{e\?\.count\}/g)?.length, 5);
  assert.equal(page.match(/ledger=\{ledger\}/g)?.length, 5);
  const charts = page.slice(page.indexOf('<AppScreen name="charts">'));
  assert.match(
    charts,
    /<DailyEarningsPanel[^>]*ledger=\{ledger\}\s+lifetimeJobs=\{e\?\.count\}/,
  );
  assert.match(
    charts,
    /<EarningsPanel[^>]*ledger=\{ledger\}\s+lifetimeJobs=\{e\?\.count\}/,
  );
});
