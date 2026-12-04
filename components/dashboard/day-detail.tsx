'use client';
import { useEffect, useState } from 'react';
import { ChevronLeft, ChevronRight } from 'lucide-react';
import { startChartPolling } from '@/lib/chart-polling';
import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogTitle,
} from '@/components/ui/dialog';
import {
  dayTone,
  PART_DAY_LABEL,
  type DailyEarning,
  type EarningsTiers,
} from '@/lib/daily-earnings';
// The zone words (Quiet, Fair, Good, Great), as the calendar's own cells say them.
import { earningsZoneWord } from './daily-earnings';
import {
  DAY_DETAIL_DAYS,
  causeLabel,
  causeSentence,
  clockAt,
  clockRange,
  dayCompare,
  dayDetailAvailable,
  dayWhy,
  duration,
  eventLabel,
  rateCompare,
  readyBySelection,
  timelineBar,
  timelineTicks,
  validDayDetail,
  type DayDetail,
  type DaySegment,
} from '@/lib/day-detail';
import { modelColor } from '@/lib/model-earnings';
import { money, shortModel } from './shared';
// Event lines from day_detail.py keep raw ids ("Loading qwen3.6-…"; it matches on that prefix):
// shown with model names (Andrew, Oct 6).
import { knownModelIds, labelIds } from '@/lib/model-label';

const longDate = (date: string) =>
  new Date(date + 'T12:00:00').toLocaleDateString([], {
    weekday: 'long',
    month: 'short',
    day: 'numeric',
  });
const shortDate = (date: string) =>
  new Date(date + 'T12:00:00').toLocaleDateString([], {
    weekday: 'short',
    day: 'numeric',
  });
const statusLabel: Record<DailyEarning['status'], string> = {
  complete: 'Complete day',
  today: 'Today',
  partial: 'Part of the day',
  settling: 'Credits still settling',
  unknown: 'Part of the day wasn’t recorded',
};
const count = new Intl.NumberFormat();
const compact = new Intl.NumberFormat([], {
  notation: 'compact',
  maximumFractionDigits: 1,
});
const words = { money, name: shortModel };
/** A selection's colour, as the hourly bars colour models (a pair gets its own). */
const selectionColor = (model: string) => modelColor(model);

function rowTitle(s: DaySegment) {
  if (s.state === 'ready') return shortModel(s.model ?? 'Unknown');
  return s.state === 'asleep' ? 'Asleep' : 'Dark';
}

/** The detail itself, without fetching: shown in the dialog and render-tested. */
export function DayDetailView({
  day,
  detail,
  tiers,
  error = '',
  filtered = false,
  partDay = false,
  now = new Date(),
}: {
  day: DailyEarning;
  detail: DayDetail | null;
  tiers: EarningsTiers | null;
  error?: string;
  /** The calendar shows a model filter; the detail is always all earnings. */
  filtered?: boolean;
  /** Day 1: BloomGauge started recording partway through it. */
  partDay?: boolean;
  now?: Date;
}) {
  const available = dayDetailAvailable(day.date, now);
  const total = detail ? detail.usd : filtered ? null : day.usd;
  const tone =
    total == null
      ? 'unknown'
      : dayTone(
          { ...day, usd: total, status: detail?.status ?? day.status },
          tiers,
        );
  const tz = detail?.timezone ?? '';
  const bar = detail ? timelineBar(detail) : [];
  const ticks = detail ? timelineTicks(detail) : [];
  const legend = detail ? readyBySelection(detail) : [];
  const why = detail ? dayWhy(detail, words) : '';
  return (
    <div className="day-detail" data-tone={tone}>
      <div className="day-detail-head">
        <strong className="day-detail-total earnings-tone" data-tone={tone}>
          {total == null ? '—' : money(total)}
        </strong>
        <span className="daily-outlook-rating earnings-tone" data-tone={tone}>
          {total == null || (!tiers && tone !== 'unknown')
            ? 'Not rated yet'
            : tone === 'unknown'
              ? partDay
                ? 'Part day'
                : 'Incomplete record'
              : `${earningsZoneWord[tone]} day`}
        </span>
      </div>
      {detail || !filtered ? (
        <p className="day-detail-split">
          {money(detail?.inferenceUsd ?? day.inferenceUsd)} from{' '}
          {detail
            ? `${count.format(detail.jobs)} paid ${detail.jobs === 1 ? 'job' : 'jobs'}`
            : 'paid jobs'}
          <span> + {money(detail?.baseUsd ?? day.baseUsd)} base rewards</span>
          {(detail?.otherUsd ?? day.otherUsd ?? 0) > 0 ? (
            <span>
              {' '}
              + {money(detail?.otherUsd ?? day.otherUsd ?? 0)} Sandbox and other pay
            </span>
          ) : null}
        </p>
      ) : null}
      {total != null && (
        <p className="day-detail-compare">
          {dayCompare(total, detail?.status ?? day.status, tiers, money)}
        </p>
      )}
      {!available ? (
        <p className="day-detail-note">
          Details are kept for the last {DAY_DETAIL_DAYS} days. This day’s total
          comes from confirmed credits.
        </p>
      ) : !detail ? (
        <p className="day-detail-note" role={error ? 'alert' : 'status'}>
          {error || 'Loading this day’s details…'}
        </p>
      ) : (
        <>
          <p className="day-detail-why">{why}</p>
          {error && (
            <p className="day-detail-note" role="alert">
              {error} Showing the last reading.
            </p>
          )}
          {detail.identified && (
            <section
              className="day-detail-section"
              aria-labelledby="day-detail-timeline"
            >
              <h3 id="day-detail-timeline">Timeline</h3>
              <div
                className="day-timeline"
                role="img"
                aria-label={`Ready ${duration(detail.hours.ready)}, dark ${duration(detail.hours.dark)}, asleep or off ${duration(detail.hours.asleep)}.`}
              >
                {bar.map((s) => (
                  <span
                    key={s.start}
                    className={`day-timeline-piece ${s.state}`}
                    style={{
                      left: `${s.left}%`,
                      width: `${s.width}%`,
                      background:
                        s.state === 'ready' && s.model
                          ? selectionColor(s.model)
                          : undefined,
                    }}
                    title={`${clockRange(s.start, s.end, tz)} · ${rowTitle(s)}${s.state === 'ready' ? '' : ` · ${causeLabel(s, shortModel)}`}`}
                  />
                ))}
              </div>
              <div className="day-timeline-ticks" aria-hidden="true">
                {ticks.map((t) => (
                  <span key={t.at} style={{ left: `${t.left}%` }}>
                    {t.label}
                  </span>
                ))}
              </div>
              <ul className="day-timeline-legend">
                {legend.map((r) => (
                  <li key={r.model}>
                    <i style={{ background: selectionColor(r.model) }} />
                    {shortModel(r.model)} · {duration(r.hours)}
                  </li>
                ))}
                {detail.hours.dark > 0 && (
                  <li>
                    <i className="dark" />
                    Dark · {duration(detail.hours.dark)}
                  </li>
                )}
                {detail.hours.asleep > 0 && (
                  <li>
                    <i className="asleep" />
                    Asleep or off · {duration(detail.hours.asleep)}
                  </li>
                )}
              </ul>
              <ol
                className="day-timeline-rows"
                tabIndex={detail.segments.length > 8 ? 0 : undefined}
                aria-label="What ran when"
              >
                {detail.segments.map((s) => (
                  <li key={s.start} className={s.state}>
                    <i
                      className={s.state}
                      style={{
                        background:
                          s.state === 'ready' && s.model
                            ? selectionColor(s.model)
                            : undefined,
                      }}
                    />
                    <div>
                      <span className="day-row-time">
                        {clockRange(s.start, s.end, tz)}
                      </span>
                      <strong>
                        {rowTitle(s)} · {duration((s.end - s.start) / 3600)}
                      </strong>
                      <small>
                        {s.state === 'ready'
                          ? `${count.format(s.jobs)} paid ${s.jobs === 1 ? 'job' : 'jobs'}`
                          : causeSentence(s, tz, words)}
                      </small>
                    </div>
                    <span className="day-row-usd">
                      {s.state === 'ready' || s.usd >= 0.01 ? money(s.usd) : ''}
                    </span>
                  </li>
                ))}
              </ol>
              {detail.today && (
                <p className="day-detail-foot">
                  Through {clockAt(detail.through, tz)}; the rest of today isn’t
                  here yet.
                </p>
              )}
            </section>
          )}
          {detail.models.length > 0 && (
            <section
              className="day-detail-section"
              aria-labelledby="day-detail-models"
            >
              <h3 id="day-detail-models">By model</h3>
              <ul className="day-models">
                {detail.models.map((m) => (
                  <li key={m.model}>
                    <div className="day-model-head">
                      <span>
                        <i style={{ background: modelColor(m.model) }} />
                        {shortModel(m.model)}
                      </span>
                      <strong>{money(m.usd)}</strong>
                    </div>
                    <dl>
                      <div>
                        <dt>Paid jobs</dt>
                        <dd>{count.format(m.jobs)}</dd>
                      </div>
                      <div>
                        <dt>Tokens</dt>
                        <dd>
                          {m.tokens == null ? '—' : compact.format(m.tokens)}
                        </dd>
                      </div>
                      <div>
                        <dt>Ready</dt>
                        <dd>
                          {m.readyHours > 0 ? duration(m.readyHours) : '—'}
                        </dd>
                      </div>
                      <div>
                        <dt>While ready</dt>
                        <dd>
                          {m.usdPerReadyHour == null
                            ? '—'
                            : `${money(m.usdPerReadyHour)}/h`}
                          {rateCompare(m, money) && (
                            <small>{rateCompare(m, money)}</small>
                          )}
                        </dd>
                      </div>
                    </dl>
                  </li>
                ))}
                <li className="day-model-base">
                  <div className="day-model-head">
                    <span>
                      <i className="base" />
                      Base rewards
                    </span>
                    <strong>{money(detail.baseUsd)}</strong>
                  </div>
                  <p>
                    {detail.otherMacs
                      ? 'Paid to your Darkbloom account for every Mac on it, for each 5 minutes a Mac was ready.'
                      : `Paid for ${duration((detail.basePeriods * 5) / 60)} of ready time, in 5-minute periods.`}
                  </p>
                </li>
              </ul>
            </section>
          )}
          {detail.excursions.length > 0 && (
            <section
              className="day-detail-section"
              aria-labelledby="day-detail-spikes"
            >
              <h3 id="day-detail-spikes">Spike moves</h3>
              <ul className="day-spikes">
                {detail.excursions.map((x) => (
                  <li key={x.start}>
                    <strong>
                      {shortModel(x.model)} · {clockRange(x.start, x.end, tz)}
                    </strong>
                    <span>
                      Earned {money(x.usd)} from {count.format(x.jobs)} paid{' '}
                      {x.jobs === 1 ? 'job' : 'jobs'}
                      {x.gainUsd != null
                        ? ` · ${x.gainUsd >= 0 ? '+' : '−'}${money(Math.abs(x.gainUsd))} against staying${x.from ? ` on ${shortModel(x.from)}` : ''}`
                        : ''}
                    </span>
                  </li>
                ))}
              </ul>
            </section>
          )}
          {detail.events.length > 0 && (
            <details className="day-detail-section day-events">
              <summary>
                What BloomGauge did ({detail.events.length}
                {detail.eventsTruncated ? '+' : ''})
              </summary>
              <ol>
                {detail.events.map((e, i) => (
                  <li key={`${e.at}-${i}`}>
                    <time>{clockAt(e.at, tz)}</time>
                    <div>
                      <strong>{eventLabel(e, shortModel)}</strong>
                      {e.detail && (
                        <small>
                          {labelIds(e.detail, [
                            e.model,
                            ...detail.models.map((m) => m.model),
                            ...knownModelIds(),
                          ])}
                        </small>
                      )}
                    </div>
                  </li>
                ))}
              </ol>
            </details>
          )}
          <p className="day-detail-foot">
            Money is confirmed credits: this Mac’s paid jobs plus your account’s
            base rewards
            {filtered ? ' (all models, whatever the calendar’s filter)' : ''}.
            Ready means BloomGauge checked the model was loaded and answering.
            {!detail.covered
              ? ` Credits weren’t recorded for ${duration(detail.uncoveredHours)} of this day, so its total may be low.`
              : ''}{' '}
            Times in {detail.timezone.replaceAll('_', ' ')}.
          </p>
        </>
      )}
    </div>
  );
}

/** The day detail dialog: opens for `day` (null = closed); ‹ › move through `days`. */
export function DayDetailDialog({
  day,
  days,
  tiers,
  paused,
  filtered,
  partDay = false,
  onPick,
  onClose,
}: {
  day: DailyEarning | null;
  days: DailyEarning[];
  tiers: EarningsTiers | null;
  paused: boolean;
  filtered: boolean;
  /** The open day is day 1 of the recorded history (a part day). */
  partDay?: boolean;
  onPick: (date: string) => void;
  onClose: () => void;
}) {
  const timezone = Intl.DateTimeFormat().resolvedOptions().timeZone;
  const [saved, setSaved] = useState<{
    key: string;
    detail: DayDetail | null;
    error: string;
  } | null>(null);
  const date = day?.date ?? '';
  const key = `${date}|${timezone}`;
  const available = !!day && dayDetailAvailable(day.date);
  const today = day?.status === 'today';
  useEffect(() => {
    if (!date || !available) return;
    return startChartPolling({
      load: async (signal) => {
        const res = await fetch(
          '/api/earnings/day?' + new URLSearchParams({ date, timezone }),
          { signal, cache: 'no-store' },
        );
        if (!res.ok)
          throw Error('This day’s details could not be loaded. Retrying.');
        const value: unknown = await res.json();
        if (!validDayDetail(value) || value.date !== date)
          throw Error('This day’s details came back incomplete. Retrying.');
        return value;
      },
      onValue: (detail) => setSaved({ key, detail, error: '' }),
      onError: (e) =>
        setSaved((old) => ({
          key,
          detail: old?.key === key ? old.detail : null,
          error: e.message,
        })),
      // Today grows; an earlier day only settles its last credits.
      intervalMs: today ? 30000 : 120000,
      repeat: !paused,
    });
  }, [key, date, timezone, available, today, paused]);
  const index = day ? days.findIndex((d) => d.date === day.date) : -1;
  const previous = index > 0 ? days[index - 1] : null;
  const next = index >= 0 && index < days.length - 1 ? days[index + 1] : null;
  const detail = saved?.key === key ? saved.detail : null;
  const error = saved?.key === key ? saved.error : '';
  return (
    <Dialog
      open={!!day}
      onOpenChange={(open) => {
        if (!open) onClose();
      }}
    >
      <DialogContent className="day-detail-dialog">
        {day && (
          <>
            <DialogTitle>{longDate(day.date)}</DialogTitle>
            <DialogDescription>
              {partDay
                ? PART_DAY_LABEL
                : statusLabel[detail?.status ?? day.status]}
              {' · '}what this day earned, and why
            </DialogDescription>
            <nav className="day-detail-nav" aria-label="Other days">
              <button
                type="button"
                disabled={!previous}
                onClick={() => previous && onPick(previous.date)}
                aria-label={
                  previous
                    ? `Previous day, ${longDate(previous.date)}`
                    : 'No earlier day'
                }
              >
                <ChevronLeft size={16} aria-hidden="true" />
                {previous ? shortDate(previous.date) : ''}
              </button>
              <button
                type="button"
                disabled={!next}
                onClick={() => next && onPick(next.date)}
                aria-label={
                  next ? `Next day, ${longDate(next.date)}` : 'No later day'
                }
              >
                {next ? shortDate(next.date) : ''}
                <ChevronRight size={16} aria-hidden="true" />
              </button>
            </nav>
            <DayDetailView
              day={day}
              detail={detail}
              tiers={tiers}
              error={error}
              filtered={filtered}
              partDay={partDay}
            />
            {/* Always reachable with a thumb, whatever the phone's status bar covers. */}
            <DialogClose className="day-detail-done">Done</DialogClose>
          </>
        )}
      </DialogContent>
    </Dialog>
  );
}
