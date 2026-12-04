'use client';
// More › Help › Activity log: everything BloomGauge did on this Mac (the event log, in plain
// words) and, on the second tab, one line per hour of what the Mac did and earned. The Mac's own
// record (native/activity_log.py, native/activity_hours.py), kept 30 days; opened only when asked
// for, and polled only while it is open and on screen.
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { startChartPolling } from '@/lib/chart-polling';
import {
  byDay,
  describe,
  readActivityFeed,
  timeText,
  usdText,
  type ActivityEvent,
  type ActivityFeed,
} from '@/lib/activity-log';
import {
  hourLines,
  hourText,
  hoursTotals,
  machineFacts,
  readActivityHours,
  type ActivityHours,
  type HourLine,
} from '@/lib/activity-hours';
import { modelLabel } from '@/lib/model-label';
import { usePageVisible } from '@/lib/use-page-visibility';
import { RequestedDetails, useScreenActive } from './app-navigation';
import { InfoTip } from './info-tip';
import { useSaveCsv } from './save-csv';
import './activity-log.css';

const PAGE = 100;
const ZONE = () =>
  encodeURIComponent(Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC');

/** The fold in Help: closed, and nothing is read until it is opened. */
export function ActivityLog() {
  return (
    <RequestedDetails
      id="activity-log"
      className="activity-log"
      summary={
        <span className="al-summary">
          Activity log
          <small>Everything BloomGauge did on this Mac</small>
        </span>
      }
    >
      <ActivityLogBody />
    </RequestedDetails>
  );
}

type Tab = 'actions' | 'hours';

function ActivityLogBody() {
  const [tab, setTab] = useState<Tab>('actions');
  return (
    <div className="al-body">
      <div className="al-head">
        <div className="al-tabs" role="group" aria-label="Activity log view">
          {(['actions', 'hours'] as const).map((id) => (
            <button
              type="button"
              key={id}
              aria-pressed={tab === id}
              onClick={() => setTab(id)}
            >
              {id === 'actions' ? 'Actions' : 'Hours'}
            </button>
          ))}
        </div>
        <InfoTip label="About the activity log">
          {tab === 'actions'
            ? 'Each model switch, restart, Manager decision, alert, setup step and saved setting, with the time it happened. Codes and numbers only: never prompts, replies or accounts. Kept 30 days on this Mac; sent to BloomGauge too while Share detailed usage data is on.'
            : 'One line per hour: how long a model was ready and serving, what it paid and what the Mac was doing. Built from the readings BloomGauge already keeps. Kept 30 days on this Mac; sent to BloomGauge too while Share detailed usage data is on.'}
        </InfoTip>
      </div>
      {tab === 'actions' ? <ActionsTab /> : <HoursTab />}
    </div>
  );
}

function useLive() {
  const screen = useScreenActive();
  const visible = usePageVisible();
  return screen && visible;
}

function ExportRow({ what, empty }: { what: 'log' | 'hours'; empty: string }) {
  const { busy, message, save } = useSaveCsv();
  return (
    <div className="al-foot">
      <button
        type="button"
        className="action"
        disabled={busy}
        onClick={() =>
          save(`/api/activity/export?what=${what}&timezone=${ZONE()}`, empty)
        }
      >
        Export CSV
      </button>
      {message && (
        <small role="status" className="al-note">
          {message}
        </small>
      )}
    </div>
  );
}

function ActionsTab() {
  const live = useLive();
  const [kind, setKind] = useState('all');
  const [detail, setDetail] = useState(false);
  const [feed, setFeed] = useState<ActivityFeed | null>(null);
  const [older, setOlder] = useState<ActivityEvent[]>([]);
  const [more, setMore] = useState(false);
  const [failed, setFailed] = useState(false);
  const [now, setNow] = useState(() => Date.now() / 1000);
  const [loadingMore, setLoadingMore] = useState(false);
  const deep = useRef(false); // older pages are on screen: stop refreshing the first one
  const query = `kind=${kind}&detail=${detail ? 1 : 0}&limit=${PAGE}`;

  // A new filter starts again from the newest page.
  const restart = () => {
    setOlder([]);
    deep.current = false;
  };
  useEffect(() => {
    if (!live) return;
    return startChartPolling({
      load: async (signal) => {
        const res = await fetch(`/api/activity/log?${query}`, {
          signal,
          cache: 'no-store',
        });
        if (!res.ok) throw Error('The activity log is unavailable.');
        const value = readActivityFeed(await res.json());
        if (!value) throw Error('Incomplete activity log response.');
        return value;
      },
      onValue: (value) => {
        setFailed(false);
        setNow(Date.now() / 1000);
        if (deep.current) return; // the person is reading further back
        setFeed(value);
        setMore(value.more);
      },
      onError: () => setFailed(true),
      intervalMs: 30000,
      repeat: true,
    });
  }, [live, query]);

  const events = useMemo(
    () => [...(feed?.events ?? []), ...older],
    [feed, older],
  );
  const showEarlier = useCallback(async () => {
    const last = events[events.length - 1];
    if (!last) return;
    setLoadingMore(true);
    try {
      // Several events can share a second: say how many of the last one's are already listed.
      const shown = events.filter((e) => e.at === last.at).length;
      const res = await fetch(
        `/api/activity/log?${query}&before=${last.at}&skip=${shown}`,
        {
          cache: 'no-store',
        },
      );
      const value = res.ok ? readActivityFeed(await res.json()) : null;
      if (!value) throw Error('unreadable');
      deep.current = true;
      setOlder((prev) => [...prev, ...value.events]);
      setMore(value.more);
    } catch {
      setFailed(true);
    } finally {
      setLoadingMore(false);
    }
  }, [events, query]);

  const days = useMemo(() => byDay(events, now), [events, now]);
  const families = (feed?.families ?? []).filter(
    (f) => (feed?.counts[f.key] ?? 0) > 0,
  );
  if (!feed)
    return (
      <p className="al-empty" role="status">
        {failed ? 'Could not read the activity log.' : 'Reading…'}
      </p>
    );
  return (
    <>
      <div className="al-filters" role="group" aria-label="Show">
        <button
          type="button"
          aria-pressed={kind === 'all'}
          onClick={() => {
            restart();
            setKind('all');
          }}
        >
          All <span>{feed.total}</span>
        </button>
        {families.map((f) => (
          <button
            type="button"
            key={f.key}
            aria-pressed={kind === f.key}
            onClick={() => {
              restart();
              setKind(f.key);
            }}
          >
            {f.label} <span>{feed.counts[f.key]}</span>
          </button>
        ))}
      </div>
      <label className="al-detail">
        <input
          type="checkbox"
          checked={detail}
          onChange={(event) => {
            restart();
            setDetail(event.target.checked);
          }}
        />
        Show the small steps too
      </label>
      {!events.length ? (
        <p className="al-empty" role="status">
          {feed.total === 0
            ? 'Nothing logged yet. Actions show up here as they happen.'
            : 'Nothing under this filter.'}
        </p>
      ) : (
        days.map((day) => (
          <section key={day.key} className="al-day" aria-label={day.heading}>
            <h3>{day.heading}</h3>
            <ul>
              {day.events.map((e, i) => {
                const line = describe(e);
                return (
                  <li
                    key={`${e.at}-${i}`}
                    className="al-row"
                    data-tone={line.tone}
                  >
                    <time dateTime={new Date(e.at * 1000).toISOString()}>
                      {timeText(e.at)}
                    </time>
                    <div>
                      <strong>{line.title}</strong>
                      {line.meta.length > 0 && (
                        <small>{line.meta.join(' · ')}</small>
                      )}
                    </div>
                  </li>
                );
              })}
            </ul>
          </section>
        ))
      )}
      {more && (
        <button
          type="button"
          className="action al-more"
          disabled={loadingMore}
          onClick={showEarlier}
        >
          Show earlier
        </button>
      )}
      {failed && (
        <p className="al-note" role="status">
          Could not refresh. Showing the last reading.
        </p>
      )}
      {!feed.logging && (
        <p className="al-note">
          This session’s actions are kept in memory only, so they are gone when
          BloomGauge quits.
        </p>
      )}
      <ExportRow what="log" empty="Nothing to export yet." />
    </>
  );
}

const compact = (n: number | null) =>
  n === null
    ? '—'
    : n >= 10000
      ? `${Math.round(n / 1000)}k`
      : n >= 1000
        ? `${(n / 1000).toFixed(1)}k`
        : `${n}`;

function HoursTab() {
  const live = useLive();
  const [span, setSpan] = useState(24);
  const [data, setData] = useState<ActivityHours | null>(null);
  const [failed, setFailed] = useState(false);
  const [open, setOpen] = useState<number | null>(null);
  const [now, setNow] = useState(() => Date.now() / 1000);
  useEffect(() => {
    if (!live) return;
    return startChartPolling({
      load: async (signal) => {
        const res = await fetch(`/api/activity/hours?hours=${span}`, {
          signal,
          cache: 'no-store',
        });
        if (!res.ok) throw Error('The hourly snapshots are unavailable.');
        const value = readActivityHours(await res.json());
        if (!value) throw Error('Incomplete hourly snapshot response.');
        return value;
      },
      onValue: (value) => {
        setFailed(false);
        setNow(Date.now() / 1000);
        setData(value);
      },
      onError: () => setFailed(true),
      intervalMs: 60000,
      repeat: true,
    });
  }, [live, span]);

  const lines = useMemo(() => hourLines(data, now, span), [data, now, span]);
  const totals = useMemo(() => hoursTotals(lines), [lines]);
  if (!data)
    return (
      <p className="al-empty" role="status">
        {failed ? 'Could not read the hourly snapshots.' : 'Reading…'}
      </p>
    );
  if (!lines.some((l) => l.known))
    return (
      <>
        <p className="al-empty" role="status">
          No hours recorded yet. The first one appears about 15 minutes after an
          hour ends.
        </p>
        <ExportRow what="hours" empty="No hours to export yet." />
      </>
    );
  return (
    <>
      <div
        className="al-totals"
        role="group"
        aria-label={`Last ${span === 24 ? '24 hours' : '7 days'}`}
      >
        <div>
          <strong>{Math.round(totals.readyMin / 6) / 10} h</strong>
          <span>ready</span>
        </div>
        <div>
          <strong>{Math.round(totals.servingMin / 6) / 10} h</strong>
          <span>serving</span>
        </div>
        <div>
          <strong>{compact(totals.requests)}</strong>
          <span>requests</span>
        </div>
        <div>
          <strong>{usdText(totals.usd)}</strong>
          <span>paid</span>
        </div>
      </div>
      <div className="al-legend" aria-hidden="true">
        <span data-k="serving">serving</span>
        <span data-k="idle">ready</span>
        <span data-k="loading">loaded, not ready</span>
      </div>
      <ul className="al-hours">
        {[...lines].reverse().map((line) => (
          <HourItem
            key={line.hour}
            line={line}
            open={open === line.hour}
            onToggle={() => setOpen(open === line.hour ? null : line.hour)}
            showDay={span > 24}
          />
        ))}
      </ul>
      <button
        type="button"
        className="action al-more"
        onClick={() => setSpan(span === 24 ? 168 : 24)}
      >
        {span === 24 ? 'Show 7 days' : 'Show 24 hours'}
      </button>
      {failed && (
        <p className="al-note" role="status">
          Could not refresh. Showing the last reading.
        </p>
      )}
      <ExportRow what="hours" empty="No hours to export yet." />
    </>
  );
}

function HourItem({
  line,
  open,
  onToggle,
  showDay,
}: {
  line: HourLine;
  open: boolean;
  onToggle: () => void;
  showDay: boolean;
}) {
  const label = showDay
    ? new Intl.DateTimeFormat(undefined, {
        weekday: 'short',
        hour: 'numeric',
      }).format(new Date(line.hour * 1000))
    : hourText(line.hour);
  const { bar } = line;
  const body = (
    <>
      <span className="al-hour-time">{label}</span>
      <span className="al-bar" role="img" aria-label={line.summary}>
        <i data-k="serving" style={{ width: `${(bar.serving / 60) * 100}%` }} />
        <i data-k="idle" style={{ width: `${(bar.idle / 60) * 100}%` }} />
        <i data-k="loading" style={{ width: `${(bar.loading / 60) * 100}%` }} />
      </span>
      <span className="al-hour-pay">{line.usdText}</span>
      <span className="al-hour-sub">
        {line.known
          ? [
              line.model,
              line.requests === null ? null : `${line.requests} requests`,
            ]
              .filter(Boolean)
              .join(' · ') || 'No model ready'
          : 'Nothing recorded'}
      </span>
    </>
  );
  if (!line.known || !line.row)
    return (
      <li className="al-hour" data-known="false">
        <div className="al-hour-face">{body}</div>
      </li>
    );
  const facts = machineFacts(line.row);
  return (
    <li className="al-hour" data-open={open}>
      <button
        type="button"
        className="al-hour-face"
        aria-expanded={open}
        onClick={onToggle}
      >
        {body}
      </button>
      {open && (
        <div className="al-hour-detail">
          {line.row.models.length > 0 && (
            <table>
              <thead>
                <tr>
                  <th>Model</th>
                  <th>Ready</th>
                  <th>Requests</th>
                  <th>Tokens in / out</th>
                  <th>Paid</th>
                </tr>
              </thead>
              <tbody>
                {line.row.models.map((m) => (
                  <tr key={m.model}>
                    <td>{modelLabel(m.model)}</td>
                    <td>{m.ready_min} min</td>
                    <td>
                      {m.requests === null ? '—' : Math.round(m.requests)}
                    </td>
                    <td>
                      {compact(m.prompt_tokens)} / {compact(m.output_tokens)}
                    </td>
                    <td>
                      {m.paid_micro === null
                        ? '—'
                        : usdText(m.paid_micro / 1e6)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
          {facts.length > 0 && (
            <dl>
              {facts.map((f) => (
                <div key={f.label}>
                  <dt>{f.label}</dt>
                  <dd>{f.value}</dd>
                </div>
              ))}
            </dl>
          )}
        </div>
      )}
    </li>
  );
}
