'use client';
import { useEffect, useState, type CSSProperties } from 'react';
import { CalendarDays } from 'lucide-react';
import { startChartPolling } from '@/lib/chart-polling';
import { usePageVisible } from '@/lib/use-page-visibility';
import {
  coloursIn,
  coloursInText,
  dailyBounds,
  dailyRefreshError,
  dayTone,
  earningsTiers,
  earningsTone,
  earningsToneLabel,
  isPartDay,
  PART_DAY_LABEL,
  validDailyEarnings,
  TIER_MIN_DAYS,
  type DailyEarning,
  type DailyEarnings,
  type EarningsTiers,
} from '@/lib/daily-earnings';
import { dayOutlook } from '@/lib/day-outlook';
import { baseNoticeKind, outlookBaseLine } from '@/lib/macos27';
import { useBaseOutside } from './macos27';
import { InfoTip } from './info-tip';
import type { ModelProjection } from '@/lib/cumulative-earnings';
import { historyStartNote, type RecordedHistory } from '@/lib/history-start';
import { useScreenActive } from './app-navigation';
import { DayDetailDialog } from './day-detail';
import {
  Choice,
  HistoryStartNote,
  RangePicker,
  money,
  shortModel,
  type Range,
} from './shared';
const labels = {
  complete: 'Complete day',
  today: 'Today · still earning',
  partial: 'Partial date selection',
  settling: 'Credits settling',
  unknown: 'Not fully recorded: BloomGauge wasn’t running',
};
// This Mac's day scale (all earnings, last 30 days) for the hour-end estimates,
// shared by every caller and refreshed at most every 10 minutes (every minute while no day is
// recorded yet, which is a new install's first minutes). `counts`: the same reading's first
// recorded day and complete days, for the first-week card (lib/first-week.ts).
export type DailyCounts = {
  historyStart: number | null;
  completeDays: number;
};
let tierCache: {
  at: number;
  tiers: EarningsTiers | null;
  counts: DailyCounts;
} | null = null;
/** The latest all-models 30-day reading (today's outlook), shared with the Pulse's tile so
 * the two don't both poll /api/earnings-daily when both are on screen. */
export let sharedOutlook: {
  at: number;
  timezone: string;
  value: DailyEarnings;
} | null = null;
export function shareOutlook(timezone: string, value: DailyEarnings) {
  sharedOutlook = { at: Date.now(), timezone, value };
}
let tierRequest: Promise<void> | null = null;
function refreshTiers() {
  if (
    tierCache &&
    Date.now() - tierCache.at <
      (tierCache.counts.historyStart == null ? 60000 : 600000)
  )
    return Promise.resolve();
  return (tierRequest ??= (async () => {
    const { start, end } = dailyBounds({ preset: '30d' });
    const params = new URLSearchParams({
      from: String(start),
      to: String(end),
      timezone: Intl.DateTimeFormat().resolvedOptions().timeZone,
    });
    try {
      const res = await fetch('/api/earnings-daily?' + params, {
        cache: 'no-store',
      });
      const value: unknown = res.ok ? await res.json() : null;
      if (validDailyEarnings(value))
        tierCache = {
          at: Date.now(),
          tiers: earningsTiers(value.days),
          counts: {
            historyStart: value.historyStart,
            completeDays: value.completeDays,
          },
        };
    } catch {}
  })().finally(() => {
    tierRequest = null;
  }));
}
export function useEarningsTiers(active = true) {
  const visible = usePageVisible();
  const [tiers, setTiers] = useState(tierCache?.tiers ?? null);
  useEffect(() => {
    if (!active || !visible) return;
    let stopped = false;
    const load = () =>
      refreshTiers().then(() => {
        if (!stopped) setTiers(tierCache?.tiers ?? null);
      });
    load();
    const timer = setInterval(load, 600000);
    return () => {
      stopped = true;
      clearInterval(timer);
    };
  }, [active, visible]);
  return tiers;
}
/** The first recorded day and the complete days of the same shared 30-day reading, for the
 * first-week card. Asked again each minute while no day is recorded yet; a reading is kept for
 * 10 minutes otherwise, and shared with the scale above, so this adds no request of its own. */
export function useDailyCounts(active = true) {
  const visible = usePageVisible();
  const [counts, setCounts] = useState(tierCache?.counts ?? null);
  useEffect(() => {
    if (!active || !visible) return;
    let stopped = false;
    const load = () =>
      refreshTiers().then(() => {
        if (!stopped) setCounts(tierCache?.counts ?? null);
      });
    load();
    const timer = setInterval(load, 60000);
    return () => {
      stopped = true;
      clearInterval(timer);
    };
  }, [active, visible]);
  return counts;
}
const dateLabel = (date: string) =>
  new Date(date + 'T12:00:00').toLocaleDateString([], {
    weekday: 'short',
    month: 'short',
    day: 'numeric',
  });
export function DailyEarningsPanel({
  paused,
  projection,
  connected = true,
  ledger,
  lifetimeJobs,
  embedded = false,
}: {
  paused: boolean;
  projection?: ModelProjection;
  connected?: boolean;
  /** The hourly ledger and Darkbloom's 1,000-job window (lib/history-start). */
  ledger?: RecordedHistory | null;
  /** Darkbloom's lifetime count of this account's earnings. */
  lifetimeJobs?: number | null;
  /** Inside the Pulse card, under the Dollars per hour bars: no card of its own (1.64). */
  embedded?: boolean;
}) {
  const [range, setRange] = useState<Range>({ preset: '30d' }),
    [model, setModel] = useState('');
  const [saved, setSaved] = useState<{
    key: string;
    data: DailyEarnings | null;
    outlook: DailyEarnings | null;
    error: string;
    outlookError: string;
  } | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  // The day whose detail dialog is open (a tap or Enter on a day opens it).
  const [explained, setExplained] = useState<string | null>(null);
  const active = useScreenActive(),
    visible = usePageVisible();
  const timezone = Intl.DateTimeFormat().resolvedOptions().timeZone;
  const key = JSON.stringify([range, model, timezone]);
  const data = saved?.key === key ? saved.data : null,
    error = saved?.key === key ? saved.error : '';
  useEffect(() => {
    if (!active || !visible || (paused && data)) return;
    return startChartPolling({
      load: async (signal) => {
        const now = new Date(),
          bounds = dailyBounds(range, now),
          outlookBounds = dailyBounds({ preset: '30d' }, now);
        const load = async ({ start, end }: { start: number; end: number }) => {
          const params = new URLSearchParams({
            from: String(start),
            to: String(end),
            timezone,
          });
          if (model) params.set('model', model);
          const res = await fetch('/api/earnings-daily?' + params, {
            signal,
            cache: 'no-store',
          });
          if (!res.ok) throw Error(dailyRefreshError(res.status));
          const value: unknown = await res.json();
          if (!validDailyEarnings(value))
            throw Error('Daily earnings returned incomplete data. Retrying.');
          return value;
        };
        // A past/custom chart selection must not become the confirmed starting
        // amount for today's outlook. Reuse the usual 30-day request when equal.
        const chart = load(bounds);
        const outlook =
          bounds.start === outlookBounds.start &&
          bounds.end === outlookBounds.end
            ? chart
            : load(outlookBounds);
        const [a, b] = await Promise.allSettled([chart, outlook]);
        if (a.status === 'rejected') throw a.reason;
        return {
          data: a.value,
          outlook: b.status === 'fulfilled' ? b.value : null,
          outlookError:
            b.status === 'rejected'
              ? 'End of day could not be refreshed. Retrying.'
              : '',
        };
      },
      onValue: (value) => {
        if (value.outlook && !model) shareOutlook(timezone, value.outlook);
        setSaved({ key, ...value, error: '' });
      },
      onError: (e) =>
        setSaved((old) => ({
          key,
          data: old?.key === key ? old.data : null,
          outlook: old?.key === key ? old.outlook : null,
          outlookError: '',
          error: e.message,
        })),
      intervalMs: 20000,
      repeat: !paused,
    });
  }, [key, active, visible, paused]);
  const days = (data?.days ?? []).filter(
    (d) => data?.historyStart == null || d.end > data.historyStart,
  );
  // Compact (TRIM-UI): the readout shows for a day the person picked, not today by default.
  const picked = selected
    ? data?.days.find((d) => d.date === selected)
    : undefined;
  const avg = data?.averageDayUsd;
  const delta =
    picked?.status === 'complete' && avg != null && avg > 0
      ? (picked.usd / avg - 1) * 100
      : null;
  const models = [
    ...new Set([
      ...(data?.models ?? saved?.data?.models ?? []),
      ...(model && model !== '@inference' ? [model] : []),
    ]),
  ];
  const padding = days.length
    ? (new Date(days[0].date + 'T12:00:00').getDay() + 6) % 7
    : 0;
  // No base reward ahead below macOS 27 (lib/macos27.ts; nothing is read with the switch off).
  const noBase = baseNoticeKind(useBaseOutside(active && visible)) === 'macos27';
  const outlook = dayOutlook(
    saved?.key === key ? saved.outlook : null,
    projection,
    Date.now() / 1000,
    connected && !error,
    paused,
    noBase,
  );
  // Colours compare days with this Mac's own last 30 complete days (same filter).
  const tiers = earningsTiers(
    (saved?.key === key ? saved.outlook : null)?.days ?? data?.days,
  );
  // Day 1 starts partway through a day, so it reads as a part day, not as time BloomGauge was
  // off, and the legend counts down to the colours. The scale reads the fixed 30-day reading,
  // so the countdown does too: the chart's own range can hold fewer days.
  const partDay = (d: DailyEarning) => isPartDay(d, data?.historyStart);
  const statusText = (d: DailyEarning) =>
    partDay(d) ? PART_DAY_LABEL : labels[d.status];
  const scaleReading =
    (saved?.key === key ? saved.outlook : null) ?? data ?? null;
  const colourDays = coloursIn(
    scaleReading?.completeDays ?? 0,
    !!scaleReading?.days.some(
      (d) =>
        isPartDay(d, scaleReading.historyStart) && d.end > Date.now() / 1000,
    ),
  );
  const explainedDay = days.find((d) => d.date === explained) ?? null;
  const hasPartDay = days.some(partDay);
  const amountText = (d: DailyEarning) =>
    d.status === 'unknown' && d.usd === 0 ? '—' : money(d.usd);
  // The longest amount sets the text size for every cell in the grid.
  const amountChars = Math.max(5, ...days.map((d) => amountText(d).length));
  const hasGapDay = days.some((d) => d.status === 'unknown' && !partDay(d));
  // The calendar starts with the recorded history: on a new install, say why.
  const historyNote = data
    ? historyStartNote({
        history: ledger,
        start: data.historyStart,
        range: dailyBounds(range),
        lifetimeJobs,
      })
    : null;
  return (
    <section
      className={`panel daily-earnings-panel${embedded ? ' is-embedded' : ''}`}
      aria-label="Daily earnings"
    >
      <div className="panel-heading">
        <div>
          <h2>
            Your earning days
            {data && (
              <InfoTip label="About your earning days" className="align-start">
                {tiers && (
                  <p>
                    Compared with this Mac’s last {tiers.days} complete days.
                  </p>
                )}
                {!tiers && (
                  <p>
                    Colours start once {TIER_MIN_DAYS} complete days exist. The
                    first day starts partway through, so it doesn’t count.
                  </p>
                )}
                {outlook.status === 'ready' && (
                  <p>
                    Today’s estimate:{' '}
                    {outlook.models.map(shortModel).join(' + ')} ·{' '}
                    {outlook.group
                      ? ''
                      : `${outlook.hours.toFixed(1)} warm hours across ${outlook.days} ${outlook.days === 1 ? 'day' : 'days'}. `}
                    {outlook.detail}{' '}
                    {outlook.includesBase
                      ? outlook.baseStopped
                        ? outlookBaseLine
                        : outlook.baseEstimated
                          ? `Account base rewards use ${outlook.baseDays} recent complete days, minus rewards already credited today.`
                          : 'Future base rewards are excluded until at least 3 complete days are available; base rewards already credited are included.'
                      : 'Base rewards are excluded by your filter.'}{' '}
                    Today’s total follows the model filter, independently of the
                    calendar date selection. This is an estimate, not guaranteed
                    earnings. Through local midnight ·{' '}
                    {timezone.replaceAll('_', ' ')}.
                  </p>
                )}
                <p>
                  {data.scope}.{' '}
                  {data.historyStart != null
                    ? `History begins ${new Date(data.historyStart * 1000).toLocaleDateString([], { month: 'short', day: 'numeric' })}. `
                    : 'No recorded history yet. '}
                  Calendar colors use confirmed credits; a dot marks a partial
                  or unfinished day. Tap a day to see why it earned what it did.{' '}
                  {paused
                    ? 'View paused'
                    : error || Date.now() / 1000 - data.at > 90
                      ? 'Saved readings'
                      : 'Confirmed credits, refreshed every 20 s'}
                  .{' '}
                  {data.chartTruncated
                    ? 'Calendar shows the latest 366 days; totals cover your full selection. Choose custom dates for earlier days.'
                    : ''}
                </p>
              </InfoTip>
            )}
          </h2>
        </div>
        <CalendarDays size={21} />
      </div>
      <div className="daily-toolbar">
        <RangePicker
          value={range}
          onChange={setRange}
          label="Daily earnings range"
          presets={['7d', '30d', '90d', 'all', 'custom']}
        />
        <Choice
          value={model}
          onChange={setModel}
          label="Daily earnings model"
          options={[
            { value: '', label: 'All earnings' },
            { value: '@inference', label: 'Inference only' },
            ...models.map((m) => ({ value: m, label: shortModel(m) })),
          ]}
        />
      </div>
      {error && (
        <p className="notice" role="alert">
          {error} {data ? 'Showing saved confirmed credits.' : ''}
        </p>
      )}
      {!data ? (
        <p className="muted">
          {error ? 'No saved readings for this range.' : '—'}
        </p>
      ) : (
        <>
          <div className="daily-summary">
            <strong>
              {money(data.usd)}
              <small> recorded in range</small>
            </strong>
            <span>
              {data.completeDays} complete days
              {avg != null ? ` · ${money(avg)} / day average` : ''}
            </span>
          </div>
          <div
            className="daily-calendar"
            tabIndex={days.length > 35 ? 0 : undefined}
            aria-label="Earnings calendar"
          >
            <div className="daily-weekdays" aria-hidden="true">
              {['M', 'T', 'W', 'T', 'F', 'S', 'S'].map((day, i) => (
                <span key={i}>{day}</span>
              ))}
            </div>
            <div
              className="daily-cells"
              style={
                {
                  '--earning-days-amount-chars': amountChars,
                } as CSSProperties
              }
            >
              {Array.from({ length: padding }, (_, i) => (
                <span key={'pad' + i} />
              ))}
              {days.map((day) => (
                <button
                  type="button"
                  key={day.date}
                  className={`daily-cell ${dayTone(day, tiers)} ${day.status !== 'complete' ? 'partial' : ''}`}
                  aria-pressed={picked?.date === day.date}
                  aria-haspopup="dialog"
                  onClick={() => {
                    setSelected(day.date);
                    setExplained(day.date);
                  }}
                  aria-label={`${dateLabel(day.date)}, ${money(day.usd)} recorded, ${statusText(day)}${partDay(day) ? '' : day.status === 'unknown' ? ', some earnings may be missing' : tiers ? `, ${earningsToneLabel[dayTone(day, tiers)]} day` : ''}`}
                >
                  <span>
                    {Number(day.date.slice(8)) === 1 || day === days[0] ? (
                      <small className="daily-month">
                        {new Date(day.date + 'T12:00:00').toLocaleDateString(
                          [],
                          { month: 'short' },
                        )}
                      </small>
                    ) : null}
                    {Number(day.date.slice(8))}
                  </span>
                  <strong>{amountText(day)}</strong>
                  {day.status !== 'complete' && <i aria-hidden="true" />}
                </button>
              ))}
            </div>
          </div>
          <HistoryStartNote note={historyNote} />
          {picked && (
            <div className="daily-readout" aria-live="polite">
              <div>
                <strong>{dateLabel(picked.date)}</strong>
                <span>{statusText(picked)}</span>
                <button
                  type="button"
                  className="daily-explain"
                  aria-haspopup="dialog"
                  onClick={() => setExplained(picked.date)}
                >
                  Why this amount?
                </button>
              </div>
              <div>
                <strong
                  className="earnings-tone"
                  data-tone={dayTone(picked, tiers)}
                >
                  {money(picked.usd)}
                </strong>
                <span>
                  {delta != null
                    ? `${Math.abs(delta).toFixed(0)}% ${delta >= 0 ? 'above' : 'below'} this range’s daily average`
                    : picked.status === 'complete'
                      ? 'At least 3 complete days needed for an average'
                      : 'Actual credits so far · no extrapolation'}
                </span>
              </div>
              <p>
                {money(picked.inferenceUsd)} inference
                {data.includesBase
                  ? ` + ${money(picked.baseUsd)} account base rewards`
                  : ''}
                {data.includesBase && (picked.otherUsd ?? 0) > 0
                  ? ` + ${money(picked.otherUsd ?? 0)} Sandbox and other pay`
                  : ''}
                .{' '}
                {partDay(picked)
                  ? 'BloomGauge started recording partway through this day.'
                  : picked.status === 'unknown'
                    ? 'Earnings from that time may be missing, not zero.'
                    : ''}
              </p>
            </div>
          )}
          <DayDetailDialog
            day={explainedDay}
            days={days}
            tiers={tiers}
            paused={paused}
            filtered={!!model}
            partDay={!!explainedDay && partDay(explainedDay)}
            onPick={(date) => {
              setSelected(date);
              setExplained(date);
            }}
            onClose={() => setExplained(null)}
          />
          <div className="daily-legend">
            {tiers ? (
              <>
                <span className="quiet">Under {money(tiers.steady)}</span>
                <span className="steady">{money(tiers.steady)}+ steady</span>
                <span className="green">{money(tiers.green)}+ good</span>
                <span className="purple">{money(tiers.purple)}+ great</span>
                <span className="gold">{money(tiers.gold)}+ outstanding</span>
              </>
            ) : (
              <span className="quiet">
                {colourDays > 0
                  ? coloursInText(colourDays)
                  : `Colours start after ${TIER_MIN_DAYS} complete days`}
              </span>
            )}
            {hasPartDay && <span className="unknown">{PART_DAY_LABEL}</span>}
            {(!hasPartDay || hasGapDay) && (
              <span className="unknown">BloomGauge wasn’t running</span>
            )}
          </div>
        </>
      )}
    </section>
  );
}

/** The day words (lib/daily-earnings.ts earningsToneLabel), under the name the day detail and
 * the hourly forecast import: Quiet, Steady, Good, Great, Outstanding. */
export { earningsToneLabel as earningsZoneWord } from '@/lib/daily-earnings';
