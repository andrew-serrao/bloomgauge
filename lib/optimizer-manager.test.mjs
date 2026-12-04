import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import {
  readManager,
  excursionsSetting,
  withoutCircularHint,
  pausedReason,
  managerHeadline,
  managerSentence,
  heldPick,
  homeSource,
  readiness,
  excursionProgress,
  armingText,
  ledgerText,
  recommendedLine,
  readRecommended,
  followLine,
  lastTripLine,
  followsRecommended,
  switchingLine,
  readManagerRules,
  cellLabel,
  evidenceTable,
  lessonText,
  lastPause,
  usd,
  readManagerSummary,
  withSummary,
  homeNoticeText,
  excursionsInDay,
  EXCURSIONS_PER_DAY,
  centsRates,
} from './optimizer-manager.ts';

const now = 1_790_000_000;
const GEMMA = 'gemma-4-26b-qat-4bit';
const QWEN = 'EigenLabs/Qwen3.8-27B-4bit-mtp';
const label = (id) =>
  ({ [GEMMA]: 'Gemma 4 26B', [QWEN]: 'Qwen 3.8 27B' })[id] ?? id;
// native/manager.py view() today, before excursions arm.
const view = (over = {}) => ({
  strategy: 'manager',
  active: true,
  action: 'hold',
  reason: `Holding home model ${GEMMA} (best paid on this Mac: $0.214 per ready hour over the last 30 days).`,
  home: {
    model: GEMMA,
    source: 'history',
    at: now - 86400,
    usdPerHour: 0.214,
    hours: 61.2,
  },
  pinned: false,
  proposal: null,
  excursion: null,
  lastExcursion: null,
  recovery: null,
  watchdog: {
    darkSince: null,
    windowSeconds: 600,
    attempts: 0,
    nextAt: null,
    reason: null,
  },
  retryAt: null,
  blocked: [],
  lastGood: { model: GEMMA, at: now - 30 },
  lastAction: null,
  ...over,
});

test('the manager view reads today’s fields and every new one as optional', () => {
  const v = readManager(view());
  assert.equal(v.strategy, 'manager');
  assert.equal(v.home.model, GEMMA);
  assert.equal(v.evidence, null);
  assert.equal(v.arming, null);
  assert.equal(v.ledger, null);
  const full = readManager(
    view({
      evidence: {
        cell: 'M5 Pro|48',
        updatedAt: now - 60,
        home: GEMMA,
        homeUsdPerHour: 0.2,
        rows: [
          {
            model: QWEN,
            usdPerHour: 0.36,
            low: 0.3,
            high: 0.42,
            ratio: 1.8,
            ratioLow: 1.4,
            providers: 7,
            source: 'cell',
            eligible: true,
            why: null,
          },
          { model: 'x', usdPerHour: 'bad' },
          null,
        ],
      },
      arming: { model: QWEN, since: now - 3900, checks: 1, needed: 2 },
      ledger: {
        days: 14,
        count: 2,
        gainUsd: 0.31,
        predictedUsd: 0.4,
        enabled: true,
        disabledReason: null,
      },
    }),
  );
  assert.equal(full.evidence.cell, 'M5 Pro|48');
  assert.equal(full.evidence.rows.length, 2);
  assert.equal(full.evidence.rows[1].usdPerHour, null);
  assert.equal(full.arming.checks, 1);
  assert.equal(full.ledger.gainUsd, 0.31);
});

test('malformed parts are dropped, never the whole view', () => {
  const v = readManager(
    view({
      home: { source: 'history' },
      excursion: { target: 3 },
      watchdog: 'dark',
      blocked: [{ model: 'a', until: now + 60 }, { model: 'b' }, 'c'],
      evidence: { rows: 'none' },
      arming: { since: now },
      ledger: [1],
    }),
  );
  assert.equal(v.home, null);
  assert.equal(v.excursion, null);
  assert.equal(v.watchdog, null);
  assert.deepEqual(v.blocked, [{ model: 'a', until: now + 60 }]);
  assert.equal(v.evidence, null);
  assert.equal(v.arming, null);
  assert.equal(v.ledger, null);
  for (const bad of [null, [], 'manager', { strategy: 'legacy' }, {}])
    assert.equal(readManager(bad), null);
});

test('the excursion setting is null until the backend has it', () => {
  assert.equal(excursionsSetting({ managerExcursions: 1 }), true);
  assert.equal(excursionsSetting({ managerExcursions: 0 }), false);
  assert.equal(excursionsSetting({ managerStrategy: 1 }), null);
  assert.equal(excursionsSetting(null), null);
});

test('directions to the page the reader is on are removed', () => {
  assert.equal(
    withoutCircularHint(
      'Wait for the current model to be Warm and ready before resuming. Open Control → Now to check progress.',
    ),
    'Wait for the current model to be Warm and ready before resuming.',
  );
  assert.equal(
    withoutCircularHint(
      'Darkbloom stopped. Automatic switching is paused. Choose a model and use Start in Control → Now to resume.',
    ),
    'Darkbloom stopped. Automatic switching is paused. Choose a model and use Start to resume.',
  );
  assert.equal(
    withoutCircularHint(
      'Automatic control is paused; choose a model in Control → Now or run `darkbloom restart`.',
    ),
    'Automatic control is paused; choose a model or run `darkbloom restart`.',
  );
  // "on the Mac" tells a phone where to go; keep it. Version numbers stay whole.
  const mac =
    'Open Control → Now on the Mac. With Darkbloom 0.9.9 or later, work finishes first.';
  assert.equal(withoutCircularHint(mac), mac);
  assert.equal(withoutCircularHint(null), '');
});

test('paused statistics give the backend’s concrete reason', () => {
  assert.equal(
    pausedReason(
      'Statistics paused · model switching, loading or pre-warming.',
    ),
    'model switching, loading or pre-warming',
  );
  assert.equal(pausedReason('Statistics paused · '), null);
  assert.equal(pausedReason(undefined), null);
  assert.equal(pausedReason('Provider is draining.'), 'Provider is draining');
});

test('headline and sentence follow the manager state; the reason is verbatim', () => {
  assert.equal(
    managerHeadline(readManager(view()), GEMMA, label, now).title,
    'Holding Gemma 4 26B',
  );
  assert.equal(
    managerHeadline(
      readManager(
        view({ pinned: true, home: { model: GEMMA, source: 'manual' } }),
      ),
      GEMMA,
      label,
      now,
    ).title,
    'Holding your pick, Gemma 4 26B',
  );
  const dark = readManager(
    view({
      reason: 'Holding home model gemma.',
      watchdog: {
        darkSince: now - 1200,
        reason:
          'qwen3.5-35b-a3b has not been ready since 5:44 AM: nothing is loaded and no work has arrived. If it is still not ready at 6:04 AM, BloomGauge restores gemma.',
        attempts: 0,
      },
    }),
  );
  assert.equal(
    managerHeadline(dark, 'qwen3.5-35b-a3b', label, now).tone,
    'attention',
  );
  assert.match(managerSentence(dark), /has not been ready since 5:44 AM/);
  // Glossary (Oct 6): "per ready hour" reads "/h"; with a label, raw ids read as display names.
  // Redesign pass 2: the backend's dollar rates read in cents per hour, as everywhere on Control.
  assert.equal(
    managerSentence(readManager(view())),
    view().reason.replace(' per ready hour', '/h').replace('$0.214/h', '21¢/h'),
  );
  assert.equal(
    managerSentence(readManager(view()), label),
    'Holding home model Gemma 4 26B (best paid on this Mac: 21¢/h over the last 30 days).',
  );
  const away = readManager(
    view({
      action: 'excursion',
      excursion: {
        target: QWEN,
        from: GEMMA,
        startedAt: now - 1800,
        predictedUsdPerHour: 0.36,
        reason: 'x',
        maxMinutes: 240,
      },
    }),
  );
  assert.match(
    managerHeadline(away, QWEN, label, now).title,
    /Trying Qwen 3\.8 27B/,
  );
  const recovering = readManager(
    view({
      recovery: {
        failedTarget: QWEN,
        previous: GEMMA,
        at: now - 60,
        attempts: 0,
      },
    }),
  );
  assert.match(
    managerHeadline(recovering, GEMMA, label, now).title,
    /Recovering after the switch to Qwen 3\.8 27B failed/,
  );
  assert.equal(
    managerHeadline(readManager(view({ active: false })), GEMMA, label, now)
      .title,
    'Manager is off',
  );
});

test('the Running row says why the Manager runs this model, never home', () => {
  assert.match(
    homeSource(readManager(view()).home, false),
    /^Best paid here · 21¢\/h over 61 h · last 30 days$/,
  );
  assert.match(
    homeSource({ model: GEMMA, source: 'manual' }, true),
    /^Kept running until you change it\.$/,
  );
  // A model you chose on Control (source 'chosen') is your pick too, pinned or not.
  assert.match(
    homeSource({ model: GEMMA, source: 'chosen' }, false),
    /^Kept running until you change it\.$/,
  );
  assert.equal(
    heldPick(readManager({ ...view(), home: { model: GEMMA, source: 'chosen' } })),
    true,
  );
  assert.equal(heldPick(readManager(view())), false);
  for (const source of ['manual', 'external', 'chosen', 'history', 'network', 'current', 'fit', 'recommended', 'other'])
    assert.doesNotMatch(homeSource({ model: GEMMA, source }, false), /\b[Hh]ome\b/);
  assert.match(
    homeSource({ model: GEMMA, source: 'external' }, true),
    /outside BloomGauge/,
  );
  assert.match(homeSource(null, false), /Not chosen yet/);
});

test('readiness always has a reason when not ready, and a since time from evidence', () => {
  assert.equal(
    readiness({ providerRunning: true, warmup: { status: 'ready' } }).state,
    'ready',
  );
  const cold = readiness({
    providerRunning: true,
    warmup: {
      status: 'cold',
      detail:
        'Darkbloom unloaded a model after warm-up. Its idle-memory policy is preserved.',
    },
    seen: now - 300,
  });
  assert.equal(cold.state, 'not-ready');
  assert.match(cold.reason, /unloaded a model after warm-up/);
  assert.equal(cold.since, now - 300);
  const dark = readiness({
    providerRunning: true,
    warmup: {
      status: 'waiting',
      detail: 'Waiting for fresh provider readiness readings.',
    },
    watchdog: {
      darkSince: now - 900,
      reason: 'qwen has not been ready since 5:44 AM',
    },
    seen: now - 30,
  });
  assert.equal(dark.since, now - 900);
  assert.equal(dark.reason, 'qwen has not been ready since 5:44 AM');
  const none = readiness({ providerRunning: true, warmup: null, seen: now });
  assert.match(none.reason, /No readiness reading/);
  assert.equal(readiness({ providerRunning: false }).state, 'stopped');
  // Glossary state words (Oct 6): never "Warm and ready" / "Warming up" / "Not ready".
  assert.equal(
    readiness({ providerRunning: true, warmup: { status: 'ready' } }).label,
    'Serving',
  );
  assert.equal(cold.label, 'Not earning');
  assert.equal(
    readiness({ providerRunning: true, warmup: { status: 'warming' } }).label,
    'Loading',
  );
  assert.equal(readiness({ providerRunning: false }).label, 'Stopped');
  assert.equal(readiness({ providerRunning: false }).reason, null);
});

test('paid in the last 10 min is Serving; a waiting warm-up never says since when (B57, Oct 8)', () => {
  // The report: Darkbloom restarted itself at 10:51 PM, BloomGauge's warm-up check never ran for
  // the new session, and Models said "Not earning since 10:51 PM (9 h 48 min)" while it served.
  const stale = {
    status: 'waiting',
    detail: 'Waiting to check the serving model’s warm-up.',
  };
  const night = now - 35_280;
  const paid = readiness({
    providerRunning: true,
    warmup: stale,
    seen: night,
    recentPaidJobs: 12,
  });
  assert.deepEqual(paid, {
    state: 'ready',
    label: 'Serving',
    reason: null,
    since: null,
  });
  // Paid jobs decide Serving over Idle too (the caller's Idle test agrees).
  assert.equal(
    readiness({
      providerRunning: true,
      warmup: stale,
      idle: true,
      recentPaidJobs: 3,
    }).label,
    'Serving',
  );
  // No paid jobs (none or unknown): not ready, with the reason, but no "since" from a wait.
  for (const recentPaidJobs of [0, null, undefined, Number.NaN]) {
    const unpaid = readiness({
      providerRunning: true,
      warmup: stale,
      seen: night,
      recentPaidJobs,
    });
    assert.equal(unpaid.state, 'not-ready');
    assert.equal(unpaid.since, null);
    assert.match(unpaid.reason, /Waiting to check/);
  }
  assert.equal(
    readiness({ providerRunning: true, warmup: null, seen: night }).since,
    null,
  );
  // The watchdog's dark time is evidence: it outranks paid jobs and gives the since.
  const dark = readiness({
    providerRunning: true,
    warmup: stale,
    watchdog: {
      darkSince: now - 600,
      reason: 'gemma has not been ready since 9:01 AM',
    },
    seen: now - 30,
    recentPaidJobs: 4,
  });
  assert.equal(dark.label, 'Not earning');
  assert.equal(dark.since, now - 600);
  // BloomGauge's own load stays Loading: jobs paid before a switch aren't the new model's.
  const loading = readiness({
    providerRunning: true,
    warmup: { status: 'warming', detail: 'Loading the model.' },
    seen: now - 60,
    recentPaidJobs: 5,
  });
  assert.equal(loading.label, 'Loading');
  assert.equal(loading.since, now - 60);
  assert.equal(
    readiness({ providerRunning: false, recentPaidJobs: 5 }).label,
    'Stopped',
  );
  // Darkbloom's own reading after its restart (native optimizer_control.outside_warmup) reads
  // like BloomGauge's own check: Serving, or Idle with no paid job in 10 min.
  const passive = {
    status: 'ready',
    detail: 'Loaded · Darkbloom reports the model warm.',
    passive: true,
  };
  assert.equal(
    readiness({ providerRunning: true, warmup: passive }).label,
    'Serving',
  );
  assert.equal(
    readiness({
      providerRunning: true,
      warmup: passive,
      idle: true,
      recentPaidJobs: 0,
    }).label,
    'Waiting for paid jobs',
  );
  // The Models card passes this Mac's count to readiness, and the model controls' pill takes
  // the same test.
  const read = (p) =>
    readFileSync(
      new URL(`../components/dashboard/${p}`, import.meta.url),
      'utf8',
    );
  assert.match(
    read('optimizer-control.tsx'),
    /readinessOf\(\{[^}]*recentPaidJobs,\s*\}\)/s,
  );
  assert.match(
    read('manual-model.tsx'),
    /: paid\s*\? 'Serving'\s*: warmup\s*\? 'Not earning'/,
  );
});

test('excursion progress, arming and ledger read as plain sentences', () => {
  const p = excursionProgress(
    {
      target: QWEN,
      startedAt: now - 1800,
      maxMinutes: 240,
      predictedUsdPerHour: 0.36,
      realizedUsdPerHour: 0.3,
    },
    now,
  );
  assert.equal(p.left, 240 * 60 - 1800);
  assert.equal(p.realized, 0.3);
  assert.equal(
    armingText(
      { model: QWEN, since: now - 3900, checks: 1, needed: 2, ratio: null },
      [{ model: QWEN, ratio: 1.8 }],
      label,
      now,
    ),
    'Qwen 3.8 27B at 1.8× what runs for 1 h 5 min · 1 of 2 checks',
  );
  assert.equal(
    armingText(
      {
        model: QWEN,
        since: now - 600,
        checks: 1,
        needed: 2,
        ratio: 1.9,
        checkSeconds: 3600,
        neededSeconds: 3600,
      },
      [],
      label,
      now,
    ),
    'Qwen 3.8 27B at 1.9× what runs for 10 min · 1 of 2 hourly checks',
  );
  // The one rule (Oct 6): every ten-minute check of the hour ahead of home.
  assert.equal(
    armingText(
      {
        model: QWEN,
        since: now - 3000,
        checks: 5,
        needed: 6,
        ratio: 2.4,
        checkSeconds: 600,
        neededSeconds: 3600,
      },
      [],
      label,
      now,
    ),
    'Qwen 3.8 27B at 2.4× what runs for 50 min · 5 of 6 ten-minute checks',
  );
  assert.equal(
    ledgerText(
      { days: 14, count: 2, gainUsd: 0.31, predictedUsd: null, enabled: true },
      GEMMA,
      label,
    ),
    '2 in 14 days · +$0.31 vs staying on Gemma 4 26B',
  );
  assert.equal(
    ledgerText({ days: 14, count: 0, gainUsd: 0, enabled: true }, GEMMA, label),
    '0 in 14 days',
  );
  // The evidence lane's off state (retired in 1.63) no longer replaces the record.
  assert.equal(
    ledgerText(
      {
        days: 14,
        count: 1,
        gainUsd: 0.05,
        enabled: false,
        disabledReason: 'Turned off in the Manager settings.',
      },
      GEMMA,
      label,
    ),
    '1 in 14 days · +$0.050 vs staying on Gemma 4 26B',
  );
  assert.equal(usd(-0.05), '−$0.050');
});

test('the Recommended row names the model, its range and what runs beside it', () => {
  assert.equal(recommendedLine(null, false, label), null);
  assert.equal(readRecommended({ model: QWEN }), null); // no estimate, no row
  const rec = readRecommended({
    model: QWEN,
    usdPerHour: 0.02,
    low: 0.02 / 3,
    high: 0.06,
    tier: 'own',
    label: 'Your recent pay',
    agrees: false,
    home: { model: GEMMA, usdPerHour: 0.008, low: 0.008 / 3, high: 0.024 },
    ranked: [],
  });
  // The source tag names the step (lib/estimate-source.ts); the line keeps the range.
  assert.deepEqual(recommendedLine(rec, false, label), {
    title: 'Qwen 3.8 27B ≈2.0¢/h',
    detail:
      '0.7–6.0¢/h. Running (Gemma 4 26B) ≈0.8¢/h. Shown only; the Manager doesn’t switch to it yet.',
    step: { tier: 'own', paid: false, ownWeight: null },
  });
  assert.match(
    recommendedLine(
      { ...rec, home: { model: GEMMA, usdPerHour: null } },
      true,
      label,
    ).detail,
    /Your pick has no estimate yet\./,
  );
  assert.deepEqual(
    recommendedLine(
      readRecommended({
        model: GEMMA,
        usdPerHour: 0.008,
        label: 'Macs like yours',
        agrees: true,
      }),
      false,
      label,
    ),
    {
      title: 'Gemma 4 26B ≈0.8¢/h',
      detail: 'Macs like yours. Same as what runs.',
      step: null,
    },
  );
  // Carried on the Manager's view; older backends send none.
  assert.equal(readManager({ strategy: 'manager' }).recommended, null);
  assert.equal(
    readManager({
      strategy: 'manager',
      recommended: { model: QWEN, usdPerHour: 0.02 },
    }).recommended.model,
    QWEN,
  );
});

test('running Recommended: its row replaces Home model, says what leads next and merges', () => {
  const following = (over = {}) => ({
    strategy: 'manager',
    active: true,
    home: {
      model: QWEN,
      source: 'recommended',
      at: now - 600,
      usdPerHour: 0.02,
      low: 0.02 / 3,
      high: 0.06,
      label: 'Your recent pay',
    },
    following: { on: true, target: QWEN, since: now - 600, lead: null, moves: 0 },
    ...over,
  });
  const v = readManager(following());
  assert.equal(followsRecommended(v), true);
  assert.deepEqual(followLine(v, label), {
    title: 'Qwen 3.8 27B ≈2.0¢/h',
    detail: 'Your recent pay, 0.7–6.0¢/h.',
    next: null,
    step: null,
  });
  // With its step (recommend.py source_of): the tag names it, the line keeps the range.
  assert.deepEqual(
    followLine(
      readManager(following({ home: { ...following().home, tier: 'class', paid: true } })),
      label,
    ),
    {
      title: 'Qwen 3.8 27B ≈2.0¢/h',
      detail: '0.7–6.0¢/h.',
      next: null,
      step: { tier: 'class', paid: true, ownWeight: null },
    },
  );
  const lead = (waiting) =>
    followLine(
      readManager(
        following({
          following: {
            on: true,
            target: QWEN,
            lead: { model: GEMMA, since: now, until: now + 900, waiting },
            moves: 2,
          },
        }),
      ),
      label,
    ).next;
  assert.match(
    lead(null),
    /^Gemma 4 26B is recommended now\. The Manager moves to it at .+ if it stays ahead\.$/,
  );
  assert.equal(
    lead('limit'),
    'Gemma 4 26B is recommended now. The Manager already moved twice this hour.',
  );
  assert.equal(
    lead('back'),
    'Gemma 4 26B is recommended now. The Manager left it under 30 min ago.',
  );
  // Your pick holds: no Recommended first row; the Recommended row shows it beside your pick.
  const picked = readManager(
    following({ home: { model: GEMMA, source: 'manual' }, pinned: true }),
  );
  assert.equal(followsRecommended(picked), false);
  assert.equal(followLine(picked, label), null);
  const rec = readRecommended({
    model: QWEN,
    usdPerHour: 0.02,
    label: 'Your recent pay',
    home: { model: GEMMA, usdPerHour: 0.008 },
  });
  assert.equal(
    recommendedLine(rec, true, label, true).detail,
    'Your recent pay. Your pick ≈0.8¢/h.',
  );
  // Off (or an older backend): today's home model.
  assert.equal(followsRecommended(readManager({ ...following(), following: null })), false);
  assert.equal(
    followsRecommended(readManager({ ...following(), following: { on: false } })),
    false,
  );
  // Headline and Switching while it runs Recommended.
  assert.equal(
    managerHeadline(readManager(following({ action: 'move' })), GEMMA, label).title,
    'Moving to Qwen 3.8 27B',
  );
  assert.equal(managerHeadline(v, GEMMA, label).title, 'Waiting to move to Qwen 3.8 27B');
  assert.equal(managerHeadline(v, QWEN, label).title, 'Holding Qwen 3.8 27B');
  assert.deepEqual(switchingLine({ mode: 'manager', allowed: null }, QWEN, false, label, true), {
    title: 'Recommended',
    detail: 'Moves when another model is recommended for 15 min and passes its checks.',
    action: 'Open switching rules',
  });
  assert.equal(
    switchingLine({ mode: 'custom', allowed: 2 }, QWEN, false, label, true).title,
    'Your rules',
  );
  // The 3-second summary keeps the target as home (native/manager.py control_summary).
  const merged = withSummary(
    v,
    readManagerSummary({ active: true, home: GEMMA, homeSource: 'recommended', pinned: false }),
  );
  assert.equal(merged.home.model, GEMMA);
  assert.equal(followsRecommended(merged), true);
  // A battery pause holds the Mac (#136): the row says nothing moves, not when it would.
  const paused = withSummary(
    v,
    readManagerSummary({ active: true, home: QWEN, homeSource: 'recommended', followPaused: true }),
  );
  assert.equal(
    followLine(paused, label).next,
    'Paused on battery. Nothing moves until the pause ends.',
  );
  // Pause now (or an add-on) holds it: the row says who, not "on battery".
  const byYou = withSummary(
    v,
    readManagerSummary({ active: true, home: QWEN, homeSource: 'recommended', followPaused: 'user' }),
  );
  assert.equal(
    followLine(byYou, label).next,
    'Paused by you. Nothing moves until you tap Resume now.',
  );
  const unknown = readManagerSummary({ active: true, home: QWEN, followPaused: 'later' });
  assert.equal(unknown.followPaused, null);
});

test('the Switching row says who can move this Mac and where to change it', () => {
  assert.equal(switchingLine(null, GEMMA, false, label), null);
  // Off, and an older Mac's Standard ('manager', gone in 1.66): the Manager runs Recommended.
  for (const mode of ['off', 'manager'])
    assert.deepEqual(switchingLine({ mode, allowed: null }, GEMMA, false, label), {
      title: 'Recommended',
      detail: 'Moves when another model is recommended for 15 min and passes its checks.',
      action: 'Open switching rules',
    });
  assert.equal(
    switchingLine({ mode: 'custom', allowed: 2 }, GEMMA, false, label).detail,
    '2 models allowed; it leaves Gemma 4 26B when a rule is met.',
  );
  assert.equal(
    switchingLine({ mode: 'custom', allowed: 0 }, GEMMA, false, label).detail,
    'No model is allowed yet, so nothing switches by rule.',
  );
  // A pinned pick pauses rules, whatever the mode.
  const pinned = switchingLine({ mode: 'manager', allowed: null }, GEMMA, true, label);
  assert.equal(pinned.title, 'Paused');
  assert.equal(pinned.action, null);
});

test('a demand-spike excursion reads as one, from the view and the 3-second summary', () => {
  // The demand-spike lane (deleted in 58): kind 'spike', home's own rate as the (no-gain) prediction.
  const spike = {
    target: QWEN,
    from: GEMMA,
    startedAt: now - 1200,
    predictedUsdPerHour: 0.108,
    realizedUsdPerHour: null,
    reason:
      'Qwen3.8 27B demand is 5x its usual and 4x Gemma 4 26B’s over the last 20 min: trying it (back to Gemma 4 26B when it fades).',
    maxMinutes: 1440,
    kind: 'spike',
  };
  const full = readManager(view({ action: 'excursion', excursion: spike }));
  assert.equal(full.excursion.kind, 'spike');
  const p = excursionProgress(full.excursion, now);
  assert.equal(p.spike, true);
  assert.equal(p.predicted, 0.108);
  // Home within 4 h at the latest (SPIKE_MAX_SECONDS), not the 24-hour cap it was saved with.
  assert.equal(p.maxSeconds, 4 * 3600);
  assert.equal(p.left, 4 * 3600 - 1200);
  const other = excursionProgress({ ...spike, kind: undefined }, now);
  assert.equal(other.spike, false);
  assert.equal(other.maxSeconds, 24 * 3600);
  const summary = readManagerSummary({
    at: now + 3,
    active: true,
    home: GEMMA,
    action: 'excursion',
    excursion: {
      target: QWEN,
      startedAt: now - 1200,
      predictedUsdPerHour: 0.108,
      kind: 'spike',
    },
  });
  assert.equal(summary.excursion.kind, 'spike');
  assert.equal(withSummary(full, summary).excursion.kind, 'spike');
  // A summary from a backend without the field keeps the view's.
  const older = readManagerSummary({
    at: now + 3,
    active: true,
    home: GEMMA,
    excursion: { target: QWEN },
  });
  assert.equal(withSummary(full, older).excursion.kind, 'spike');
});

test('evidence rows are best first with the home model marked', () => {
  assert.equal(cellLabel('M5 Pro|48'), 'M5 Pro 48 GB');
  assert.equal(cellLabel(null), 'this Mac’s hardware class');
  const rows = evidenceTable(
    readManager(
      view({
        evidence: {
          cell: 'M5 Pro|48',
          rows: [
            { model: GEMMA, usdPerHour: 0.2 },
            { model: 'none', usdPerHour: null },
            { model: QWEN, usdPerHour: 0.36 },
          ],
        },
      }),
    ).evidence,
    GEMMA,
  );
  assert.deepEqual(
    rows.map((r) => [r.model, r.home]),
    [
      [QWEN, false],
      [GEMMA, true],
      ['none', false],
    ],
  );
});

test('trial rows and per-model lessons read, and a lesson reads as a plain sentence', () => {
  const QWEN35 = 'qwen3.5-35b-a3b';
  const tried = new Date(2026, 8, 28, 10).getTime() / 1000;
  const until = tried + 3 * 3600 + 14 * 86400;
  const evidence = readManager(
    view({
      evidence: {
        cell: 'M5 Pro|48',
        home: GEMMA,
        rows: [
          { model: QWEN35, eligible: true, trial: true, demandRatio: 2.1 },
        ],
        trialDemandRatio: 1.5,
        lessons: [
          {
            model: QWEN35,
            triedAt: tried,
            until,
            home: GEMMA,
            code: 'faded',
            factor: 1.9,
          },
          { model: 'no-until' },
          'bad',
        ],
      },
    }),
  ).evidence;
  assert.equal(evidence.rows[0].trial, true);
  assert.equal(evidence.rows[0].demandRatio, 2.1);
  assert.equal(evidence.trialDemandRatio, 1.5);
  assert.equal(evidence.lessons.length, 1);
  const day = (t) =>
    new Date(t * 1000).toLocaleDateString([], {
      month: 'short',
      day: 'numeric',
    });
  const names = (id) =>
    ({ [GEMMA]: 'Gemma 4 26B', [QWEN35]: 'Qwen 3.5 35B' })[id] ?? id;
  assert.equal(
    lessonText(evidence.lessons[0], GEMMA, names),
    `Qwen 3.5 35B: tried ${day(tried)}, paid less than Gemma 4 26B; needs stronger evidence until ${day(until)}.`,
  );
  assert.match(day(tried), /Sep 28/);
  assert.match(
    lessonText(
      { ...evidence.lessons[0], code: 'early-exit', home: null },
      GEMMA,
    ),
    /: tried .*, ended early, paying less than gemma-4-26b-qat-4bit; needs stronger evidence until /,
  );
  // An older backend has neither: empty, not an error.
  const old = readManager(view({ evidence: { rows: [] } })).evidence;
  assert.deepEqual([old.lessons, old.trialDemandRatio], [[], null]);
  assert.deepEqual(
    [old.windowMinutes, old.bar, old.minPeers],
    [null, null, null],
  );
});

test('the one rule: its numbers and each row’s checks read (Oct 6)', () => {
  const evidence = readManager(
    view({
      evidence: {
        cell: 'M5 Pro|48',
        home: GEMMA,
        windowMinutes: 60,
        checks: 6,
        checkSeconds: 600,
        bar: 1.5,
        minPeers: 5,
        rows: [
          { model: GEMMA, why: 'home' },
          {
            model: QWEN,
            ratio: 2.4,
            checks: 6,
            needed: 6,
            ahead: 5,
            source: 'chip',
            why: 'not ahead at every check',
          },
        ],
      },
    }),
  ).evidence;
  assert.deepEqual(
    [evidence.windowMinutes, evidence.bar, evidence.minPeers],
    [60, 1.5, 5],
  );
  const row = evidence.rows[1];
  assert.deepEqual(
    [row.checks, row.needed, row.ahead, row.source],
    [6, 6, 5, 'chip'],
  );
  assert.deepEqual(
    [evidence.rows[0].checks, evidence.rows[0].needed],
    [null, null],
  );
});

test('the latest pause is reported until automatic control is on again', () => {
  const paused = {
    at: now - 600,
    kind: 'paused',
    model: QWEN,
    detail: 'Restoring after the failed switch did not work twice.',
  };
  assert.equal(lastPause([paused]).detail, paused.detail);
  assert.equal(
    lastPause([paused, { at: now - 60, kind: 'resumed', detail: 'On' }]),
    null,
  );
  assert.equal(
    lastPause([{ at: now - 900, kind: 'resumed', detail: '' }, paused]).at,
    now - 600,
  );
  assert.equal(lastPause(null), null);
});

test('the 3-second control summary refreshes the live facts of the 30-second view', () => {
  const full = readManager(
    view({
      arming: {
        model: QWEN,
        since: now - 60,
        checks: 1,
        needed: 2,
        ratio: 1.9,
      },
      evidence: { cell: 'M5 Pro|48', rows: [{ model: QWEN, ratio: 1.9 }] },
      ledger: { days: 14, count: 1, gainUsd: 0.2, enabled: true },
    }),
  );
  // native/manager.py control_summary(), mid-excursion, a minute later.
  const summary = readManagerSummary({
    at: now + 60,
    active: true,
    home: GEMMA,
    homeSource: 'history',
    pinned: false,
    action: 'excursion',
    reason: `Excursion to ${QWEN}: public data`,
    watchdog: null,
    recovery: null,
    excursion: {
      target: QWEN,
      startedAt: now,
      predictedUsdPerHour: 0.36,
      realizedUsdPerHour: 0.3,
      endReason: null,
    },
    arming: null,
    unknownField: 1,
  });
  const merged = withSummary(full, summary);
  assert.equal(merged.action, 'excursion');
  assert.equal(merged.reason, `Excursion to ${QWEN}: public data`);
  assert.equal(merged.excursion.target, QWEN);
  assert.equal(merged.excursion.realizedUsdPerHour, 0.3);
  assert.equal(merged.arming, null);
  assert.equal(merged.home, full.home); // same home: the full record stays
  assert.equal(merged.evidence, full.evidence);
  assert.equal(merged.ledger, full.ledger);
  // A released pin shows at once; a dark Mac shows the watchdog's time and reason.
  const pinned = readManager(
    view({ pinned: true, home: { model: QWEN, source: 'manual' } }),
  );
  const released = withSummary(pinned, { ...summary, excursion: null });
  assert.equal(released.pinned, false);
  assert.equal(released.home.model, GEMMA);
  const dark = withSummary(full, {
    ...summary,
    action: 'recover',
    reason: 'Gemma has not been ready since 1:00 PM',
    watchdog: {
      darkSince: now - 700,
      reason: 'Gemma has not been ready since 1:00 PM',
    },
    excursion: null,
  });
  assert.equal(dark.watchdog.darkSince, now - 700);
  assert.equal(dark.watchdog.windowSeconds, 600);
  // No summary (legacy, stale control status): the full view as it was.
  assert.equal(withSummary(full, null), full);
  assert.equal(withSummary(null, summary), null);
  assert.equal(readManagerSummary(null), null);
  assert.equal(
    readManagerSummary({ excursion: { target: '' } }).excursion,
    null,
  );
});

test('under the manager the daily limit counts only excursions, capped at three', () => {
  const run = (at, kind) => ({ id: at, at, decision: { kind } });
  const runs = [
    run(now - 60, 'excursion'),
    run(now - 120, 'home'),
    run(now - 600, 'stall-recovery'),
    run(now - 3600, 'excursion'),
    run(now - 90000, 'excursion'), // older than 24 h
    run(now - 7200, 'upgrade'), // a legacy run
    { id: 1, at: 'x' },
  ];
  assert.deepEqual(excursionsInDay(runs, 24, now), { used: 2, limit: 3 });
  assert.equal(EXCURSIONS_PER_DAY, 3);
  // A lower "Maximum automatic moves" is the limit.
  assert.deepEqual(excursionsInDay(runs, 1, now), { used: 2, limit: 1 });
  assert.deepEqual(excursionsInDay(undefined, 4, now), { used: 0, limit: 3 });
});

test('the manager daily cap matches the backend', async () => {
  const { readFile } = await import('node:fs/promises');
  const python = await readFile(
    new URL('../native/excursions.py', import.meta.url),
    'utf8',
  );
  assert.equal(
    Number(python.match(/^MAX_PER_DAY = (\d+)/m)[1]),
    EXCURSIONS_PER_DAY,
  );
});

test('a network home and a planned home change read, explain and merge', () => {
  const GPT = 'gpt-oss-20b';
  // native/manager.py view() for a new M5 Pro 48 on gpt-oss: a change to gemma is announced.
  const notice = {
    model: GEMMA,
    from: GPT,
    at: now,
    until: now + 7200,
    usdPerHour: 0.048,
    low: 0.01,
    currentUsdPerHour: null,
    ownUsdPerHour: 0.011,
    providers: 9,
    cell: 'M5 Pro|48',
  };
  const v = readManager(
    view({
      home: { model: GPT, source: 'current', at: now },
      homeNotice: notice,
      reason: `Holding home model ${GPT}. Switching to ${GEMMA} at 5:40 PM: it pays best on Macs like yours.`,
    }),
  );
  assert.equal(v.homeNotice.model, GEMMA);
  assert.equal(v.homeNotice.until, now + 7200);
  assert.equal(readManager(view()).homeNotice, null);
  assert.equal(
    readManager(view({ homeNotice: { model: GEMMA } })).homeNotice,
    null,
  );
  assert.match(
    managerHeadline(v, GPT, label, now).title,
    /^Switching to Gemma 4 26B at /,
  );
  const text = homeNoticeText(v.homeNotice, label);
  assert.match(
    text,
    /^BloomGauge will switch to Gemma 4 26B at .*, which pays best on Macs like yours \(≈4\.8¢\/h on M5 Pro 48 GB Macs\)\. gpt-oss-20b made 1\.1¢\/h here over the last day\.$/,
  );
  // The network home once chosen.
  assert.equal(
    homeSource(
      { model: GEMMA, source: 'network', usdPerHour: 0.048, cell: 'M5 Pro|48' },
      false,
    ),
    'Chosen from Macs like yours: ≈4.8¢/h on Macs with your chip and memory',
  );
  assert.match(
    homeSource({ model: GEMMA, source: 'network' }, false),
    /Macs like yours/,
  );
  // A new Mac whose class has no public data: chosen on its stand-in class, said so, $ as a range.
  const standIn = {
    cell: 'M4 Max|128',
    for: 'M5 Max|128',
    step: 1,
    ratio: 1.1245,
    low: 0.6,
    high: 1.7,
  };
  const chosen = readManager({
    ...view(),
    home: {
      model: GEMMA,
      source: 'network',
      usdPerHour: 0.054,
      cell: 'M4 Max|128',
      standIn,
    },
  }).home;
  assert.deepEqual(chosen.standIn, standIn);
  assert.equal(
    homeSource(chosen, false),
    'Chosen from Macs most like yours (M4 Max 128 GB): about 3.2–9.2¢/h estimated for this Mac · no public data yet for M5 Max 128 GB',
  );
  assert.equal(
    homeSource({ ...chosen, usdPerHour: null }, false),
    'Chosen from Macs most like yours (M4 Max 128 GB) · no public data yet for M5 Max 128 GB',
  );
  const noticed = readManager({
    ...view(),
    homeNotice: {
      ...v.homeNotice,
      usdPerHour: 0.054,
      cell: 'M4 Max|128',
      standIn,
    },
  }).homeNotice;
  assert.match(
    homeNoticeText(noticed, label),
    /^BloomGauge will switch to Gemma 4 26B at .*, which pays best on Macs most like yours \(about 3\.2–9\.2¢\/h estimated for this Mac from M4 Max 128 GB Macs; no public data yet for M5 Max 128 GB\)\. gpt-oss-20b made 1\.1¢\/h here over the last day\.$/,
  );
  // A malformed stand-in is dropped: the plain network wording.
  const odd = readManager({
    ...view(),
    home: {
      model: GEMMA,
      source: 'network',
      usdPerHour: 0.048,
      standIn: { cell: 'x', for: 'M5 Max|128' },
    },
  }).home;
  assert.equal(odd.standIn, null);
  assert.match(
    homeSource(odd, false),
    /^Chosen from Macs like yours: ≈4\.8¢\/h/,
  );
  // The 3-second summary carries the saved notice; "Keep current" clears it at once.
  const summary = readManagerSummary({
    at: now + 3,
    active: true,
    home: GPT,
    pinned: false,
    homeNotice: {
      model: GEMMA,
      from: GPT,
      at: now,
      until: now + 7200,
      usdPerHour: 0.048,
    },
  });
  assert.equal(withSummary(v, summary).homeNotice.ownUsdPerHour, 0.011);
  const kept = withSummary(v, { ...summary, pinned: true, homeNotice: null });
  assert.equal(kept.homeNotice, null);
  assert.equal(
    managerHeadline(kept, GPT, label, now).title,
    `Holding your pick, ${GPT}`,
  );
  // An older backend without the field leaves the view's notice alone.
  const older = readManagerSummary({ at: now + 3, active: true, home: GPT });
  assert.equal('homeNotice' in older, false);
  assert.equal(withSummary(v, older).homeNotice.model, GEMMA);
});

test('the last-resort home: announced without $, then said why it is home (beta 53)', () => {
  const GPT = 'gpt-oss-20b';
  const QWEN9 = 'Qwen3.5-9B';
  const tooBig =
    'Too big for this Mac: loading it needs about 22 GB of free memory, and a 24 GB Mac never has that much free.';
  // native/manager.py last_resort: what view() sends during the notice.
  const v = readManager(
    view({
      home: { model: GPT, source: 'current', at: now },
      homeNotice: {
        model: QWEN9,
        from: GPT,
        at: now,
        until: now + 1800,
        kind: 'fit',
        basis: 'size',
        tooBig,
      },
    }),
  );
  assert.equal(v.homeNotice.kind, 'fit');
  assert.match(
    managerHeadline(v, GPT, label, now).title,
    /^Switching to Qwen3\.5-9B at /,
  );
  const text = homeNoticeText(v.homeNotice, label);
  assert.match(
    text,
    /^gpt-oss-20b can’t fit this Mac’s memory\. The Manager will switch to Qwen3\.5-9B at .+ unless you keep the current model\.$/,
  );
  assert.doesNotMatch(text, /\$/);
  // A network notice reads as before (no kind).
  assert.equal(
    readManager(
      view({ homeNotice: { model: GEMMA, from: GPT, until: now + 1 } }),
    ).homeNotice.kind,
    null,
  );
  // Once home: the source line says why, by its basis.
  const home = readManager(
    view({ home: { model: QWEN9, source: 'fit', basis: 'estimate', at: now } }),
  ).home;
  assert.equal(home.basis, 'estimate');
  assert.equal(
    homeSource(home, false),
    'Fits this Mac · best starting estimate of your downloaded models',
  );
  assert.equal(
    homeSource({ model: QWEN9, source: 'fit', basis: 'network' }, false),
    'Fits this Mac · pays best of your downloaded models on Macs like yours',
  );
  assert.equal(
    homeSource({ model: QWEN9, source: 'fit' }, false),
    'A downloaded model that fits this Mac',
  );
});

test('the 3-second summary keeps the 30-second view’s weighing-a-switch watch while the mode holds', () => {
  const watch = {
    model: QWEN,
    state: 'watching',
    since: now - 600,
    armsAt: now + 600,
    holdMinutes: 25,
    passing: 2,
    needed: 5,
    gain: 0.05,
    need: 0.03,
    whyText: null,
    until: null,
    reset: null,
  };
  const full = readManager(
    view({ rules: { mode: 'manager', allowed: 3, watch } }),
  );
  assert.equal(full.rules.watch.model, QWEN);
  const base = {
    at: now + 3,
    active: true,
    home: GEMMA,
    pinned: false,
    action: null,
    reason: null,
    watchdog: null,
    recovery: null,
    excursion: null,
    arming: null,
  };
  // control_summary sends who decides, without the watch: it must not wipe it.
  const same = withSummary(
    full,
    readManagerSummary({ ...base, rules: { mode: 'manager', allowed: 3 } }),
  );
  assert.equal(same.rules.mode, 'manager');
  assert.equal(same.rules.watch.state, 'watching');
  // The mode changed since the view was read: the old watch is not carried over.
  const custom = withSummary(
    full,
    readManagerSummary({ ...base, rules: { mode: 'custom', allowed: 3 } }),
  );
  assert.equal(custom.rules.mode, 'custom');
  assert.equal(custom.rules.watch, undefined);
  // A summary without rules leaves the view's alone.
  assert.equal(
    withSummary(full, readManagerSummary(base)).rules.watch.state,
    'watching',
  );
});

test('Control writes every dollar rate in cents, including "$X an hour" (1.63 consistency audit)', () => {
  assert.equal(
    centsRates('pay now: about $0.052/h on Qwen against $0.048/h at home, $0.012/h more than the switch needs'),
    'pay now: about 5.2¢/h on Qwen against 4.8¢/h at home, 1.2¢/h more than the switch needs',
  );
  assert.equal(centsRates('about $0.052 an hour on Qwen'), 'about 5.2¢/h on Qwen');
  assert.equal(centsRates('about $0.048/h'), 'about 4.8¢/h');
  assert.equal(centsRates('$0.202/h vs $0.188/h'), '20¢/h vs 19¢/h');
  assert.equal(centsRates('no rate here'), 'no rate here');
});

test('a hardware class reads the same in every screen and in Python (shared cases)', async () => {
  const { readFileSync } = await import('node:fs');
  const { cellLabel: healthLabel } = await import('./network-health.ts');
  const { classLabel } = await import('./macs-like-yours.ts');
  const { cases } = JSON.parse(
    readFileSync(new URL('../native/class_label_cases.json', import.meta.url), 'utf8'),
  );
  for (const [cell, label] of cases) {
    assert.equal(cellLabel(cell), label, cell);
    assert.equal(healthLabel(cell), label, cell);
    assert.equal(classLabel(cell), label, cell);
  }
});

test('guardian-why cellName gives the shared class words too', () => {
  const src = readFileSync(new URL('./guardian-why.ts', import.meta.url), 'utf8');
  assert.match(src, /memory === 'all'\) return `\$\{cell\.slice\(0, at\)\}, any memory`/);
});

test('the watch reads its candidate list, and drops a row that cannot be read', () => {
  const rules = readManagerRules({
    mode: 'manager',
    allowed: 3,
    watch: {
      state: 'idle',
      candidates: [
        {
          model: 'q',
          state: 'under',
          usdPerHour: 0.02,
          homeUsdPerHour: 0.012,
          gain: 0.008,
          need: 0.02,
          passing: 0,
          needed: 3,
          basis: 'class',
        },
        { model: 'bad', state: 'sideways', usdPerHour: 1 },
        { model: 'nopay', state: 'behind' },
      ],
    },
  });
  assert.equal(rules.watch.candidates.length, 1);
  assert.equal(rules.watch.candidates[0].model, 'q');
  assert.deepEqual(readManagerRules({ mode: 'manager', watch: { state: 'idle' } }).watch.candidates, []);
});

test('the Last trip row names the model it left, never home', () => {
  const ex = {
    target: QWEN,
    from: GEMMA,
    startedAt: 0,
    endedAt: 7200,
    realizedUsdPerHour: 0.041,
    homeUsdPerHour: 0.095,
    booked: true,
  };
  assert.equal(
    lastTripLine(ex, label),
    'Qwen 3.8 27B · 4.1¢/h over 2 h vs ≈9.5¢/h on Gemma 4 26B',
  );
  assert.equal(
    lastTripLine({ ...ex, from: null }, label),
    'Qwen 3.8 27B · 4.1¢/h over 2 h vs ≈9.5¢/h had it stayed',
  );
  const card = new URL('../components/dashboard/manager-status.tsx', import.meta.url);
  assert.doesNotMatch(readFileSync(card, 'utf8'), /Back to home model/);
});

test('the Manager card never says home: a Running row, Run Recommended on any pick (Andrew, Oct 29)', async () => {
  const { readFileSync } = await import('node:fs');
  const card = readFileSync(
    new URL('../components/dashboard/manager-status.tsx', import.meta.url),
    'utf8',
  ).replace(/\/\/.*$|\/\*[\s\S]*?\*\/|\{\/\*[\s\S]*?\*\/\}/gm, '');
  assert.doesNotMatch(card, /Home model|'[^'\n]*\b[Hh]ome\b[^'\n]*'|`[^`\n]*\bhome (by|at|pays)\b/);
  assert.match(card, /Running/);
  assert.match(card, /Run Recommended/);
  assert.match(card, /following && held && onReleasePin/);
});
