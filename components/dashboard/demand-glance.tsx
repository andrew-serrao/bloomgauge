'use client';
import { memo, useEffect, useMemo, useState } from 'react';
import { PayLevelsLine } from './pay-levels';
import { startChartPolling } from '@/lib/chart-polling';
import { useDemandHistory } from './demand-history';
import {
  loadHistoryNow,
  loadReading,
  usualLoad,
  type LoadReading,
} from '@/lib/model-load';
import { modelColor, modelDash } from '@/lib/model-earnings';
import { usePageVisible } from '@/lib/use-page-visibility';
import { useScreenActive } from './app-navigation';
import {
  ExpectedPayOverTime,
  PAYS_NOW_TITLE,
  usePayNow,
  type PayNow,
} from './model-scores';
import { usePayWindow } from '@/lib/pay-window-store';
import { PaysNowRanges } from './pay-ranges';
import { NOW_AVERAGE } from '@/lib/model-scores';
import { readStatusJSON } from '@/lib/connection-status';
import { sharedGet } from '@/lib/shared-get';
import { readOptimizerLive, type OptimizerLive } from '@/lib/optimizer-live';
import { asPayEstimate } from '@/lib/expected-pay';
import { cellLabel, readManager, usd } from '@/lib/optimizer-manager';
import { paceCents } from '@/lib/earnings-pulse';
import {
  CHIP_LABEL,
  chipRows,
  estimateText,
  pressureText,
  rankCandidates,
  readZonesView,
  rowZonesOnPay,
  runMinutes,
  sourceText,
  stableZone,
  thresholdText,
  TOP_ROWS,
  topRows,
  verdict,
  managerStatus,
  zoneChipText,
  zoneGaps,
  zoneLabel,
  zonesFor,
  zoneTable,
  yardstickContext,
  yardstickText,
  viewYardstick,
  type PayEstimate,
  type RankHold,
  type ZoneRow,
} from '@/lib/pay-zones';
import { startingCurveFor } from '@/lib/network-estimate';
import {
  loadBandText,
  liveGroupText,
  readLiveGroup,
  readTypicalNow,
  typicalAt,
  windowText,
  type LiveGroupRow,
  type TypicalAt,
} from '@/lib/typical-mac';
import { busierText, usualRange } from '@/lib/usual-range';
import { labeler } from './manager-status';
import { CompareByLoadLink } from './compare-by-load-link';
import { ZoneBar, ZoneScale } from './pay-zone-bar';
import { InfoTip } from './info-tip';
import { SourceTag } from './source-tag';
import { useExpectedPay } from './use-expected-pay';
import { useHourlyLoads } from './use-hourly-loads';
import { PaidBuildNotice, useManagerList } from './paid-build-notice';
import { useAppNavigation } from './app-navigation';

const ZONES_TIMEOUT_MS = 25000;

const remembered = (key: string, fallback: string) => {
  try {
    return localStorage.getItem(key) || fallback;
  } catch {
    return fallback;
  }
};
const remember = (key: string, value: string) => {
  try {
    localStorage.setItem(key, value);
  } catch {
    /* A remembered choice is a convenience. */
  }
};

/** Network demand for the models that matter: a verdict, per-model pay zones, and the chart. */
export const DemandGlance = memo(function DemandGlance({
  paused,
  pay = false,
  zonesOnly = false,
}: {
  paused: boolean;
  /** Overview (Andrew, Oct 18): Expected pay by model up front; load and requests fold away. Since
   * Oct 28 its lines over time lead the card; Load now, by model sits under them (Oct 29). */
  pay?: boolean;
  /** Analysis › Models (Andrew, Oct 28): Load now, by model alone; on Overview too since Oct 29. */
  zonesOnly?: boolean;
}) {
  // One read of the expected pay for the chart over time and Pays now below it.
  const payNow = usePayNow(pay, paused, '1d', NOW_AVERAGE);
  const [payWindow, setPayWindow] = usePayWindow();
  // Every model this Mac can run, or the top 3 (Andrew, Oct 29: all by default, the owner's
  // choice); remembered in this browser, like the range.
  const [allRows, setAllRows] = useState(
    () => remembered('bloom.demand-glance.rows', 'all') !== 'top',
  );
  const [live, setLive] = useState<OptimizerLive | null>(null);
  const [view, setView] = useState<ReturnType<typeof readZonesView> | null>(
    null,
  );
  const active = useScreenActive();
  const pageVisible = usePageVisible();

  // The zones read the last day (now, time in zone) and week (usual level at this hour);
  // the chart reads its own range, reusing either when it is the same one.
  const day = useDemandHistory('24h', 60000, paused);
  const week = useDemandHistory('7d', 30 * 60000, paused);

  // What the optimizer is serving and weighing; without it the card shows the busiest three.
  useEffect(() => {
    if (!active || !pageVisible) return;
    return startChartPolling({
      load: async (signal) =>
        readOptimizerLive(
          await sharedGet('/api/optimizer/live', 20000, signal, (r) =>
            readStatusJSON(r, 'Manager status'),
          ),
        ),
      onValue: setLive,
      onError: () => setLive(null),
      intervalMs: 60000,
      repeat: !paused,
    });
  }, [paused, active, pageVisible]);

  // What the Manager is doing, its evidence, this Mac's class and pay curves. A failed read
  // keeps the last good one, as the demand history does: dropping it turned every row into
  // generic zones with no home or fallback role and short-id names until the next read a
  // minute later (Andrew's iPhone over Tailscale, Oct 1 18:10; the phone listener sends the
  // same zones as the Mac's). It gets 25 s (a phone's link can be slow) and retries in 10 s.
  useEffect(() => {
    if (!active || !pageVisible) return;
    return startChartPolling({
      load: async (signal) => {
        const now = Math.floor(Date.now() / 1000);
        return readZonesView(
          await sharedGet(
            `/api/optimizer?view=zones&from=${now - 3600}&to=${now}`,
            50000,
            signal,
            (r) => readStatusJSON(r, 'Manager status'),
            ZONES_TIMEOUT_MS,
          ),
        );
      },
      onValue: setView,
      onError: () => {},
      intervalMs: 60000,
      timeoutMs: ZONES_TIMEOUT_MS + 5000,
      retryMs: 10000,
      repeat: !paused,
    });
  }, [paused, active, pageVisible]);

  const manager = useMemo(() => readManager(view?.manager), [view]);
  // Each model's Load per hour this week (the network view), for the usual range under its bar.
  const hourly = useHourlyLoads(paused);
  // Class rows: the hosted network view's zones (ZONE_SPAN) where it has enough data, else the static
  // Oct 1-Oct 20 table (lib/pay-zones.ts zoneTable).
  const table = useMemo(
    () => zoneTable(view?.classZones ?? null),
    [view?.classZones],
  );
  // The same chip at any memory size: for a model this Mac's class has no row for (1.61), drawn
  // gray and never named best.
  const chip = useMemo(
    () => chipRows(view?.classZones ?? null, view?.cell ?? null),
    [view?.classZones, view?.cell],
  );
  // What every row compares with (Andrew, Oct 7): this Mac's own hours across all models, last 7
  // days (Fair from its usual hour, Good from a good one, Great from a top one); Gemma's usual pay
  // (`reference`) until this Mac has 24 warm hours. Control → Manager's rule reads the same one
  // (viewYardstick).
  const { yardstick } = useMemo(
    () => viewYardstick(view, manager, table),
    [view, manager, table],
  );
  const goodText = yardstickText(yardstick, paceCents);
  // The app's model labels: catalog names when known ("Qwen 3.8 27B"), else the short id.
  const label = useMemo(() => labeler(view?.names), [view]);
  const serving = live?.currentModel ?? view?.currentModel ?? null;

  // The expected pay per model (native/expected_pay.py): the one $/h every row shows, for the next
  // hour. Until it arrives (or when it cannot be read) the rows keep their old curve estimate.
  const modelIds = useMemo(
    () => (day.data?.models ?? []).map((m) => m.id),
    [day.data?.models],
  );
  const expectedPay = useExpectedPay(modelIds);
  // Every model this Mac can run, each with its zone and its $/h at its Load now.
  const all = useMemo(() => {
    const models = day.data?.models ?? [];
    if (!models.length) return [] as CardRow[];
    const byId = new Map(models.map((m) => [m.id, m]));
    // Each model's Load now and usual: the Pulse's Load line reads the same helper from the
    // same history (lib/model-load.ts), so Overview shows one Load per model.
    const now = new Map(
      models.map((m) => [m.id, loadReading(day.data, week.data, m.id, hourly)]),
    );
    const load = new Map<string, number>();
    now.forEach((n, id) => {
      if (n?.requests != null) load.set(id, n.requests);
    });
    const fits = new Set<string>([
      ...(live?.candidates ?? []).map((c) => c.model),
      ...(manager?.evidence?.rows ?? []).map((r) => r.model),
      ...Object.keys(view?.payCurves?.models ?? {}),
    ]);
    // BloomGauge's starting curves for this Mac (display only), for models it has run little.
    const starting = (model: string) =>
      startingCurveFor(view?.startingCurves, model);
    const context = {
      curves: view?.payCurves ?? null,
      // The same $/h levels for every row, the home model's and the class rows' too.
      ...yardstickContext(yardstick),
      cell: view?.cell ?? null,
      table,
      chip,
      starting,
    };
    const home = manager?.home?.model ?? null;
    const hour = loadHistoryNow(day.data!);
    // What the middle Mac of this class earned lately (public file; display only).
    const typical = readTypicalNow(view?.typicalNow);
    // Macs like yours over their last 60 minutes (shared pay, from one Mac), ahead of the file.
    const liveGroup = readLiveGroup(view?.liveGroup);
    const candidates = rankCandidates({ serving, fits, load });
    // No levels set yet: no words, no colored zones, until the owner sets them (Andrew, Oct 27).
    const unrated = yardstick.basis === 'unset';
    return candidates.map((model): CardRow => {
      const reading = now.get(model) ?? null;
      // The word, the bar and "good from" are read off the row's own ≈$/h against the yardstick
      // (zonesOnPay), so they can't disagree with the figure beside them (Andrew, Oct 26: Gemma
      // at about 1¢/h read "Good"). With expected pay (#126) the figure at the dot is that number.
      const expected = expectedPay?.get(model) ?? null;
      const onPay = rowZonesOnPay({
        model,
        zones: zonesFor(model, context),
        curves: view?.payCurves ?? null,
        table,
        starting: starting(model),
        cell: view?.cell ?? null,
        serving: model === serving,
        at: reading?.load ?? null,
        warm: reading?.warm ?? null,
        requests: reading?.requests ?? null,
        yardstick,
        expected: expected?.usdPerHour ?? null,
      });
      // No levels set yet: no words, no colored zones, until the owner sets them (Andrew, Oct 27).
      const zones =
        unrated && onPay.kind === 'zones'
          ? { ...onPay, fair: null, good: null, great: null }
          : onPay;
      const range = usualRange(hourly, model, hour, reading?.load ?? null);
      const points = byId
        .get(model)!
        .chart.map((p) => ({ at: p.at, pressure: p.pressure ?? null }));
      // The reading now (the last few minutes, lib/model-load.ts NOW_SECONDS) is the newest
      // step of the walk, so the zone and its "for N min" follow it, not a 10-minute mean.
      if (reading) points.push({ at: reading.at, pressure: reading.load });
      const stable = stableZone(points, zones, day.data?.bucketSeconds ?? 240);
      const { zone, minutes } = unrated
        ? { zone: null, minutes: null }
        : stable;
      return {
        model,
        role:
          model === serving ? 'serving' : model === home ? 'home' : 'ranked',
        zones,
        zone,
        pressure: reading?.load ?? null,
        minutes,
        warm: reading?.warm ?? null,
        requests: reading?.requests ?? null,
        usual: reading
          ? reading.usual
          : usualLoad(day.data, week.data, model, hourly),
        // Where it sat in 9 of 10 hours this week, and how its Load now compares.
        range: range && { lo: range.lo, hi: range.hi },
        busier: range?.busier ?? null,
        trend: reading?.trend ?? null,
        // $/h on the zones' own basis: this Mac's R3 curve at the demand it would see now, or
        // the class table's bin at the current pressure (never this Mac's curve under table zones).
        // The card ranks on it (topRows).
        // Scaled by what this Mac was paid over the last hours against what the estimate said
        // (pay_calibration recent): a quiet market lowers the figure, as the rings and the rank.
        // A model with no expected pay has nothing to stand on: no figure, not the curve's guess
        // (a model not served read 2.8¢ an hour where it earned 0.5¢).
        // The expected pay (native/expected_pay.py), the one pay figure every screen shows: a
        // model without one has no figure, never the curve's guess (retired Oct 27: a model not
        // served read 2.8¢ an hour on it where it earned 0.5¢; Qwen 3.5 9B 0.1¢ against 11¢).
        estimate: expectedPay?.has(model)
          ? asPayEstimate(expectedPay.get(model)!)
          : null,
        typical: typicalAt(typical, model, reading?.load ?? null),
        live: Object.hasOwn(liveGroup, model) ? liveGroup[model] : null,
        home: model === home,
        unrated,
      };
    });
  }, [
    day.data,
    week.data,
    live,
    view,
    manager,
    serving,
    yardstick,
    table,
    chip,
    hourly,
    expectedPay,
  ]);
  // The three that would pay most now (Andrew, Oct 7), the order held 5 min unless a zone
  // changes (on the history's own clock, which moves with each minute's read); the serving model
  // on its own line when it isn't one of them.
  const [hold, setHold] = useState<RankHold | null>(null);
  const ranked = useMemo(() => {
    const top = topRows(all, {
      serving,
      hold,
      now: day.data ? loadHistoryNow(day.data) * 1000 : 0,
      limit: allRows ? all.length : TOP_ROWS,
    });
    return { ...top, all };
  }, [all, serving, hold, day.data, allRows]);
  // Kept for the next read (React's "adjust state while rendering": the next render keeps it,
  // so this settles at once).
  if (ranked.hold !== hold) setHold(ranked.hold);
  const rows = ranked.rows;
  // Serving but not one of the three: "Serving: Gemma 4 26B · Fair", no bar.
  const servingLine =
    serving && !rows.some((r) => r.model === serving) && rows.length > 0
      ? {
          name: label(serving),
          zone: ranked.serving?.zone ?? null,
          word: ranked.serving?.zone
            ? zoneChipText(ranked.serving.zone, ranked.serving.zones)
            : null,
        }
      : null;

  // The sentence reads the rows best first, then the serving model's row and what the Manager
  // is trying or watching (so it can still say so when that model isn't one of the three); what
  // it says about every model ("Quiet for every model", "No other model is in its good zone")
  // it judges over every row the card has (ranked.all), not just these.
  const sentenceRows = useMemo(() => {
    const out = [...rows];
    const add = (model: string | null | undefined) => {
      const row = model ? ranked.all.find((r) => r.model === model) : null;
      if (row && !out.includes(row)) out.push(row);
    };
    add(ranked.serving?.model);
    if (manager?.active) {
      add(manager.excursion?.target);
      add(manager.arming?.model);
      if (manager.action === 'excursion') add(manager.proposal?.target);
    }
    return out;
  }, [rows, ranked, manager]);
  const sentence = useMemo(
    () =>
      rows.length
        ? verdict(
            sentenceRows,
            manager
              ? {
                  active: manager.active,
                  homeModel: manager.home?.model ?? null,
                  excursionTarget: manager.excursion?.target ?? null,
                  proposalTarget:
                    manager.action === 'excursion'
                      ? (manager.proposal?.target ?? null)
                      : null,
                  arming: manager.arming,
                }
              : null,
            label,
            ranked.all,
          )
        : '',
    [rows, sentenceRows, manager, label, ranked.all],
  );

  // The one line the card keeps in words: what the Manager is trying, watching or moving to.
  const managerLine = useMemo(
    () =>
      manager?.active
        ? managerStatus(
            sentenceRows,
            {
              homeModel: manager.home?.model ?? null,
              excursionTarget: manager.excursion?.target ?? null,
              proposalTarget:
                manager.action === 'excursion'
                  ? (manager.proposal?.target ?? null)
                  : null,
              arming: manager.arming,
            },
            label,
          )
        : null,
    [sentenceRows, manager, label],
  );


  function chooseRows(next: boolean) {
    setAllRows(next);
    remember('bloom.demand-glance.rows', next ? 'all' : 'top');
  }
  const unset = yardstick.basis === 'unset';
  const levelsLine = (
    <PayLevelsLine
      levels={view?.payLevels ?? null}
      onSaved={(payLevels) => setView((v) => (v ? { ...v, payLevels } : v))}
    />
  );

  // Overview: Expected pay over time leads, then these bars under a smaller title (Andrew, Oct 29:
  // they went missing from Overview when the chart took their place).
  const ZonesTitle = pay ? 'h3' : 'h2';
  const zonesHead = (
    <>
          <ZonesTitle id={pay ? undefined : 'demand-glance-title'}>
            Load now, by model
            {rows.length > 0 && (
              <InfoTip
                label="About Load now, by model"
                className="align-start"
              >
                How busy each model is right now, set against your Fair, Good
                and Great levels, so you can see why a model pays what it does.
                The ¢/h on each row is the same number as Pays now.
              </InfoTip>
            )}
          </ZonesTitle>
          {rows.length > 0 && (
            <p className="demand-sub">
              Load is requests per warm Mac.{' '}
              {/* No levels yet, no green to point at: a 1.65 user read the gray bars as lost data. */}
              {unset
                ? 'The zones turn green once you set your levels.'
                : 'Greener pays more.'}
            </p>
          )}
    </>
  );

  return (
    <section
      className="panel demand-glance"
      aria-labelledby="demand-glance-title"
    >
      <div className="demand-glance-head">
        <div>
          <div className="eyebrow">MODEL DEMAND</div>
          {!pay && zonesHead}
        </div>
      </div>
      {/* Overview (Andrew, Oct 29): Pays now leads, the one number per model now; then how that
          number moved, then the load behind it. */}
      {pay && <PayNowGlance pay={payNow} paused={paused} />}
      {managerLine && (
        <p className="demand-manager-line" role="status">
          <strong>{managerLine.lead}</strong>
          {managerLine.rest}
        </p>
      )}
      {pay && (
        <ExpectedPayOverTime
          pay={payNow}
          enabled
          paused={paused}
          win={payWindow}
          onWin={setPayWindow}
        />
      )}
      {/* The bars say it for the eye; the sentence stays for a screen reader. */}
      {sentence && <p className="sr-only">{sentence}</p>}
      {!pay && !sentence && (
        <div className="empty">
          {day.error || (day.data ? 'No demand recorded yet.' : '—')}
        </div>
      )}
      {/* Unset: the ask sits above the bars, where it is seen; set: under the key, as before. */}
      {pay && rows.length > 0 && (
        <div className="demand-glance-zones-head">{zonesHead}</div>
      )}
      {rows.length > 0 && unset && levelsLine}
      {rows.length > 0 && (
        <div className="pay-zones">
          <ol aria-label={`Load and where each model pays. ${goodText}.`}>
            {rows.map((r) => (
              <ZoneRowView
                key={r.model}
                row={r}
                serving={r.model === serving}
                label={label}
              />
            ))}
          </ol>
          {servingLine && (
            <p className="pay-zone-serving">
              Serving: <strong>{servingLine.name}</strong>
              {servingLine.word && (
                <>
                  {' · '}
                  <span
                    className="pay-zone-chip"
                    data-zone={servingLine.zone ?? undefined}
                  >
                    {servingLine.word}
                  </span>
                </>
              )}
            </p>
          )}
          <ZoneScale
            compact
            range={rows.some((r) => r.range)}
            nodata={rows.some((r) => zoneGaps(r.zones).length > 0)}
            beyond={rows.some((r) => !!r.zones.beyond?.length)}
            chip={rows.some((r) => r.zones.source === 'chip')}
          />
          {ranked.all.length > TOP_ROWS && (
            <div
              className="demand-glance-ranges pay-zone-count"
              role="group"
              aria-label="Models shown"
            >
              <button
                type="button"
                aria-pressed={!allRows}
                onClick={() => chooseRows(false)}
              >
                Top {TOP_ROWS}
              </button>
              <button
                type="button"
                aria-pressed={allRows}
                onClick={() => chooseRows(true)}
              >
                All {ranked.all.length}
              </button>
            </div>
          )}
          {!unset && levelsLine}
        </div>
      )}
      {/* Demand over time left Overview (Andrew, Oct 30 pass): Analysis › Network has the same
          chart. */}
      {/* 1.63: Demand joined Analysis, so one link: Analysis, at this card's model. */}
      {!zonesOnly && (
        <div className="demand-glance-foot">
          <CompareByLoadLink model={serving} />
        </div>
      )}
    </section>
  );
});

/** A row's role in words: the rows and the chart legend say the same. */
const roleText = (role: ZoneRow['role'], home: boolean) =>
  role === 'serving' && home
    ? `${roleLabel.serving} · ${roleLabel.home}`
    : roleLabel[role];

// Andrew, Oct 7: the rows are the models that pay most now, so no "fallback" or "for comparison";
// only the serving model and the one the Manager runs say what they are.
const roleLabel: Record<ZoneRow['role'], string> = {
  serving: 'serving',
  home: 'Manager’s model',
  ranked: '',
};

/** A card row: a ranked model's zones, reading and $/h at its Load now. */
type CardRow = ZoneRow & {
  warm: number | null;
  requests: number | null;
  usual: number | null;
  /** The usual range this week (lib/usual-range.ts) and the share of hours busier than now. */
  range: { lo: number; hi: number } | null;
  busier: number | null;
  trend: LoadReading['trend'];
  estimate: PayEstimate | null;
  /** What the middle Mac of this class earned lately on this model at a load like this one,
   * beside the estimate above (the public file, lib/typical-mac.ts); null: no figure for this
   * model at this load (too few fresh hours), or no reading. */
  typical: TypicalAt | null;
  /** Macs like yours over their last 60 minutes on this model (lib/typical-mac.ts readLiveGroup):
   * shown instead of `typical` where there is one; null: none sent in the last 20 minutes. */
  live: LiveGroupRow | null;
  home: boolean;
  /** No Fair, Good or Great until the owner sets them (yardstick 'unset', Andrew, Oct 27). */
  unrated?: boolean;
};

function ZoneRowView({
  row,
  serving,
  label,
}: {
  label: (model: string) => string;
  row: CardRow;
  serving: boolean;
}) {
  // One short line under the bar ("Load 0.41 · good from 0.17"); the rest behind the ⓘ (Andrew,
  // Oct 15: the bars were fine, the text bloat was the summary above them).
  const load =
    row.pressure != null ? `Load ${pressureText(row.pressure)}` : null;
  const detail =
    row.pressure != null
      ? `Load ${pressureText(row.pressure)}${row.trend ? ` ${row.trend}` : ''}`
      : null;
  const busier = busierText(row.busier);
  const facts = [
    detail && busier ? `${detail}, ${busier}` : detail,
    row.unrated ? null : thresholdText(row.zones),
    row.minutes != null && (row.zone === 'good' || row.zone === 'great')
      ? `in its ${zoneLabel[row.zone].toLowerCase()} zone for ${row.minutes >= 90 ? `${Math.round(row.minutes / 60)} h` : `${row.minutes} min`}${serving ? '' : ` (runs like this usually last ~${runMinutes(row.model)} min)`}`
      : null,
    row.warm != null ? `${Math.round(row.warm)} warm Macs` : null,
    row.estimate ? estimateText(row.estimate, usd, cellLabel) : null,
    row.live
      ? `Macs like yours now: ${liveGroupText(row.live, usd)}. Real pay, shared by Bloomgauge Macs. The figure above is the Manager’s estimate; its tag says where it comes from.`
      : row.typical
      ? `Typical Mac now: the middle of ${row.typical.macs}+ Macs like this one with this model loaded earned about ${usd(row.typical.usd)}/h at ${loadBandText(row.typical)}, over ${row.typical.hours} hours of ${windowText(row.typical.window)}. Public data at list price, so a rough guide. The figure above is the Manager’s estimate; its tag says where it comes from.`
      : null,
  ].filter(Boolean);
  const source = sourceText(row.zones, cellLabel);
  // No $/h to read at this demand (no reading, or a table bin with too few windows): say where
  // the zones come from instead.
  if (!row.estimate && row.zones.kind !== 'none')
    facts.push(`zones from ${source}`);
  return (
    <li className="pay-zone-row" data-serving={serving || undefined}>
      <div className="pay-zone-name">
        <svg width="16" height="8" aria-hidden="true">
          <line
            x1="1"
            x2="15"
            y1="4"
            y2="4"
            stroke={modelColor(row.model)}
            strokeWidth={serving ? 4 : 3}
            strokeDasharray={modelDash(row.model) ? '4 2' : undefined}
            strokeLinecap="round"
          />
        </svg>
        <strong>{label(row.model)}</strong>
        {roleText(row.role, row.home) && (
          <small>{roleText(row.role, row.home)}</small>
        )}
        {row.zones.source === 'chip' && <small>{CHIP_LABEL}</small>}
        {row.zone && (
          <span
            className="pay-zone-chip"
            data-zone={row.zone}
            data-rough={row.zones.source === 'chip' ? '' : undefined}
          >
            {zoneChipText(row.zone, row.zones)}
          </span>
        )}
        {row.estimate && (
          <span className="pay-zone-pay">≈{usd(row.estimate.usd)}/h</span>
        )}
        {row.estimate?.expected && (
          <SourceTag
            source={{ ...row.estimate.expected, paid: !!row.estimate.expected.paid }}
            title={`${label(row.model)} · ≈${usd(row.estimate.usd)}/h`}
            className="align-end"
          />
        )}
        {/* One pay figure a row (Andrew, Oct 29): the typical Mac's stays in the ⓘ. */}
        <InfoTip label={`More about ${label(row.model)}`} className="align-end">
          <ul className="pay-zone-more">
            {facts.map((fact) => (
              <li key={String(fact)}>{fact}</li>
            ))}
          </ul>
        </InfoTip>
      </div>
      <ZoneBar
        zones={row.zones}
        pressure={row.pressure}
        usual={row.usual}
        source={source}
        range={row.range}
      />
      <p className="pay-zone-facts">
        {[load, row.unrated ? null : thresholdText(row.zones)]
          .filter(Boolean)
          .join(' · ')}
      </p>
    </li>
  );
}

/** Overview > Model demand (Andrew, Oct 18): what each model pays now, up front. Since Oct 27 the
 * ranked ranges (C1) in place of the curve's lines, the same list as What pays now. */
function PayNowGlance({ pay, paused }: { pay: PayNow; paused: boolean }) {
  // The Manager list: a $0 build without its paid build, and rows the Manager can't choose.
  const list = useManagerList(true, paused);
  const { navigate } = useAppNavigation();
  return (
    <div className="pay-now-glance" role="group" aria-label={PAYS_NOW_TITLE}>
      <h2 id="demand-glance-title">
        {PAYS_NOW_TITLE}
        <InfoTip label="About Pays now, by model" className="align-start">
          What each model should pay this Mac per warm hour right now, from
          requests (base rewards are separate): the dot is the Manager’s number
          and the bar where its past pay usually landed. Use it to pick a model
          now; the tag says where each number comes from.
        </InfoTip>
      </h2>
      <p className="demand-sub">
        Per warm hour on this Mac, now. Requests only.
      </p>
      {list?.on && (
        <PaidBuildNotice
          swaps={list.paidBuilds}
          action={{
            label: 'Edit the list →',
            onClick: () => navigate('now#controls'),
          }}
        />
      )}
      <PaysNowRanges pay={pay} list={list} />
    </div>
  );
}
