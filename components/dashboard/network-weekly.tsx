'use client';
import { useEffect, useMemo, useState } from 'react';
import { useAppNavigation, useScreenActive } from './app-navigation';
import { usePageVisible } from '@/lib/use-page-visibility';
import { useStudy } from './model-research';
import { num, RangePicker, type Range } from './shared';
import { Segmented } from './lazy-fold';
import { FoldRow, StdRows } from './std-rows';
import {
  busiestCell,
  currentWeekHour,
  heatLevel,
  validWeeklyNetwork,
  type WeeklyNetwork,
  type WeeklyMetric,
} from '@/lib/network-weekly';

const days = [
  'Monday',
  'Tuesday',
  'Wednesday',
  'Thursday',
  'Friday',
  'Saturday',
  'Sunday',
];
const hour = (h: number) => `${h % 12 || 12}${h % 24 < 12 ? 'am' : 'pm'}`;
const period = (h: number) => `${hour(h)}–${hour((h + 1) % 24)}`;
// One "k" case across Analysis (Network now's 669k, Activity's 365k).
const compact = (v: number) =>
  new Intl.NumberFormat('en-US', {
    notation: 'compact',
    maximumFractionDigits: 1,
  })
    .format(v)
    .replace('K', 'k');
/** Under a week of recorded hours, no hour is named the busiest (the 1.62 review: "Monday,
 * 9am–10am" from 1.1 days). */
const WEEK_HOURS = 7 * 24;
const stamp = (at: number | null, zone: string) =>
  at === null
    ? 'No hourly history yet'
    : new Date(at * 1000).toLocaleString('en-US', {
        timeZone: zone,
        month: 'short',
        day: 'numeric',
        hour: 'numeric',
        minute: '2-digit',
      });
const metrics = [
  { value: 'requestsPerMinute', label: 'Requests / minute' },
  { value: 'tokensPerSecond', label: 'Network tokens/s' },
] as const satisfies readonly { value: WeeklyMetric; label: string }[];
const readClock = () => ({
  at: Date.now(),
  zone: Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC',
});

export function WeeklyTraffic({ paused }: { paused: boolean }) {
  const [range, setRange] = useState<Range>({ preset: '30d' });
  const [metric, setMetric] = useState<WeeklyMetric>('requestsPerMinute');
  const [selection, setSelection] = useState<number | null>(null);
  const [part, setPart] = useState<number | null>(null);
  const [clock, setClock] = useState(readClock);
  const active = useScreenActive(),
    visible = usePageVisible();
  useEffect(() => {
    if (!active || !visible) return;
    let timer: ReturnType<typeof setTimeout>;
    const refresh = () => {
      clearTimeout(timer);
      setClock(readClock());
      timer = setTimeout(refresh, 60000 - (Date.now() % 60000) + 50);
    };
    refresh();
    window.addEventListener('focus', refresh);
    window.addEventListener('pageshow', refresh);
    return () => {
      clearTimeout(timer);
      window.removeEventListener('focus', refresh);
      window.removeEventListener('pageshow', refresh);
    };
  }, [active, visible]);
  // Returning to this screen starts at now; tapping cells remains an explicit inspection.
  useEffect(() => {
    if (active) {
      setSelection(null);
      setPart(null);
    }
  }, [active]);
  const current = useMemo(() => currentWeekHour(clock.at, clock.zone), [clock]);
  const { mobile } = useAppNavigation();
  const { data, error } = useStudy<WeeklyNetwork>(
    `/api/network/weekly?timezone=${encodeURIComponent(clock.zone)}`,
    range,
    paused,
    (d) => validWeeklyNetwork(d) && d.timezone === clock.zone,
    300000,
  );
  const best = busiestCell(data?.cells ?? [], metric);
  const selected = data?.cells[selection ?? current.index];
  const max = best?.[metric] ?? 0;
  const firstHour = mobile
    ? (part ?? Math.floor((selected?.hour ?? 9) / 6)) * 6
    : 0;
  const hours = Array.from(
    { length: mobile ? 6 : 24 },
    (_, i) => firstHour + i,
  );
  const unit =
    metric === 'requestsPerMinute' ? 'requests / min' : 'network tokens/s';
  const selectionDates =
    selected?.dates.filter((d) => d[metric] !== null) ?? [];
  const min = selectionDates.length
    ? Math.min(...selectionDates.map((d) => d[metric]!))
    : null;
  const high = selectionDates.length
    ? Math.max(...selectionDates.map((d) => d[metric]!))
    : null;
  const recordedDays = num((data?.observedHours ?? 0) / 24, 1);
  const daysText = `${recordedDays} ${recordedDays === '1' ? 'day' : 'days'}`;
  const thin = !!data && data.observedHours < WEEK_HOURS;
  // A day with no reading in any hour folds into one line under the grid; today's row and a
  // picked one stay.
  const empty = (day: number) =>
    !!data &&
    day !== current.day &&
    day !== selected?.day &&
    data.cells.slice(day * 24, day * 24 + 24).every((c) => c[metric] === null);
  const shownDays = days.filter((_, day) => !empty(day));
  const emptyDays = days.filter((_, day) => empty(day));
  const zone = clock.zone.replaceAll('_', ' ');
  return (
    <section
      className="panel weekly-traffic"
      aria-label="Weekly network traffic"
    >
      {/* Redesign pass 2: the title with the card's one period picker, the answer, then one
          segmented metric. The heatmap is blue on a neutral ground: how busy, not pay. */}
      <div className="panel-heading">
        <div>
          <h2>Busiest hours of the week</h2>
        </div>
        <RangePicker
          label="Weekly traffic date range"
          value={range}
          onChange={setRange}
          presets={['7d', '30d', '90d', 'all']}
        />
      </div>
      <p className="card-answer">
        {thin ? (
          `Busiest hours show after a week of data (${daysText} so far).`
        ) : best ? (
          <>
            <strong>
              {days[best.day]}, {period(best.hour)}
            </strong>{' '}
            is the busiest hour, at {num(max)} {unit}.
          </>
        ) : data ? (
          'Not enough covered hours yet: each needs 80% of it recorded.'
        ) : error ? (
          'The weekly pattern isn’t loaded.'
        ) : (
          'Reading saved network history…'
        )}
      </p>
      <Segmented
        label="Weekly traffic metric"
        value={metric}
        onChange={setMetric}
        options={metrics}
      />
      {error && (
        <p className="notice" role="status">
          {error} {data ? 'Showing the last loaded pattern.' : ''}{' '}
          {paused ? 'Resume to retry.' : 'Retrying automatically.'}
        </p>
      )}
      {data && (
        <>
          {mobile && (
            <div
              className="weekly-parts"
              role="group"
              aria-label="Heatmap time of day"
            >
              {['12am–6am', '6am–12pm', '12pm–6pm', '6pm–12am'].map(
                (label, i) => (
                  <button
                    key={label}
                    type="button"
                    aria-pressed={firstHour === i * 6}
                    onClick={() => {
                      setPart(i);
                      setSelection((selected?.day ?? 0) * 24 + i * 6);
                    }}
                  >
                    {label}
                  </button>
                ),
              )}
            </div>
          )}
          <div
            className="weekly-grid"
            style={{
              gridTemplateColumns: `38px repeat(${hours.length},minmax(0,1fr))`,
            }}
            role="group"
            aria-label={`Traffic heatmap in ${clock.zone}, ${unit}. Select an hour for values and coverage.`}
          >
            <span className="weekly-corner">Day</span>
            {hours.map((h) => (
              <span className="weekly-hour" key={h}>
                {mobile ? hour(h) : h % 3 === 0 ? hour(h) : ''}
              </span>
            ))}
            {days.map((name, day) =>
              !shownDays.includes(name) ? null : (
                <div className="weekly-row" key={name}>
                  <span className="weekly-day">{name.slice(0, 3)}</span>
                  {hours.map((h) => {
                    const c = data.cells[day * 24 + h],
                      value = c[metric],
                      level = heatLevel(value, max),
                      chosen = selected?.day === day && selected.hour === h,
                      now = day === current.day && h === current.hour;
                    const label = `${name}, ${period(h)} ${clock.zone}${now ? ', current hour' : ''}: ${value === null ? 'insufficient coverage' : `${num(value)} ${unit}, ${c.days} recorded dates`}`;
                    return (
                      <button
                        key={h}
                        type="button"
                        className={`weekly-cell heat-${level ?? 'missing'}`}
                        aria-label={label}
                        title={label}
                        aria-current={now ? 'time' : undefined}
                        aria-pressed={chosen}
                        onClick={() => setSelection(day * 24 + h)}
                      >
                        {now && (
                          <small
                            className="weekly-now-marker"
                            aria-hidden="true"
                          >
                            Now
                          </small>
                        )}
                        <span>
                          {mobile
                            ? value === null
                              ? '—'
                              : compact(value)
                            : ''}
                        </span>
                        {c.days === 1 && value !== null && (
                          <i aria-hidden="true" />
                        )}
                      </button>
                    );
                  })}
                </div>
              ),
            )}
          </div>
          {emptyDays.length > 0 && (
            <p className="weekly-empty-days">
              {emptyDays.map((d) => d.slice(0, 3)).join(', ')}: not enough data
              yet
            </p>
          )}
          <div className="weekly-legend">
            <span>Quiet</span>
            <div className="weekly-scale" aria-hidden="true">
              {[0, 1, 2, 3, 4, 5].map((n) => (
                <i key={n} className={`heat-${n}`} />
              ))}
            </div>
            <span>{compact(max)} · busiest</span>
            <span>
              <i className="weekly-missing-key" /> Unknown
            </span>
            <span>• One date</span>
          </div>
          <div className="weekly-selection" aria-live="polite">
            <div>
              <strong>
                {selected
                  ? `${days[selected.day]}, ${period(selected.hour)}${selection === null ? ' (now)' : ''}`
                  : 'Select an hour'}
              </strong>
              <span>
                {selected?.[metric] != null
                  ? `${num(selected[metric])} ${unit}`
                  : 'Not enough covered data'}
              </span>
            </div>
            <p>
              {selected && selected.possibleDays
                ? `${selected.days} of ${selected.possibleDays} past ${days[selected.day]}s recorded, ${num(selected.expectedSeconds ? (selected.observedSeconds / selected.expectedSeconds) * 100 : 0)}% coverage.`
                : ''}{' '}
              {min !== null && high !== null && selectionDates.length > 1
                ? `Across dates: ${num(min)} to ${num(high)} ${unit}.`
                : ''}
            </p>
          </div>
          <StdRows foot>
            {!!selected?.dates.length && (
              <FoldRow
                label="Dates behind this hour"
                line={`${days[selected.day]}, ${period(selected.hour)}`}
                className="weekly-dates"
              >
                <ul>
                  {selected.dates.map((d) => (
                    <li key={d.date}>
                      <span>{d.date}</span>
                      <strong>
                        {d[metric] === null
                          ? 'Insufficient coverage'
                          : `${num(d[metric])} ${unit}`}
                      </strong>
                      <small>{num(d.coverage * 100)}% recorded</small>
                    </li>
                  ))}
                </ul>
              </FoldRow>
            )}
            <FoldRow
              label="How this is counted"
              line={`${data.qualifiedDates < 28 ? 'An early pattern' : 'The pattern'} from ${daysText}, ${zone} time`}
              className="weekly-method-fold"
            >
              <p>
                Each cell averages that weekday and hour, from the whole
                Darkbloom network’s recorded request and output-token rates, not
                this Mac’s earnings. Hours with no readings stay unknown; a
                recorded zero stays zero.
              </p>
              <p>
                Hourly history starts{' '}
                {stamp(data.hourlyHistoryStart, data.timezone)}; this view
                covers {stamp(data.coverageStart, data.timezone)} to{' '}
                {stamp(data.coverageEnd, data.timezone)}. Each date-hour needs
                80% coverage, and averages are weighted by recorded seconds.
              </p>
              <p>
                Left out: the unfinished hour, {num(data.coarseBuckets)}{' '}
                readings longer than an hour, {num(data.boundaryBuckets)} at the
                range’s edges and {num(data.invalidBuckets)} invalid or
                overlapping. Refreshes every five minutes.
              </p>
            </FoldRow>
          </StdRows>
        </>
      )}
    </section>
  );
}
