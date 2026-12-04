'use client';
// Analysis › Network › Network demand (Andrew, Oct 20): is demand across Darkbloom growing, and
// which models make it up. One row of bars per model, each on its own scale, with all models
// together on top (Andrew, Oct 22), the last 7 days against the 7 before, the whole history this
// Mac has saved, in tokens or requests, with Darkbloom's label for each model (1.64;
// lib/network-demand.ts, native/network_supply_demand.py).
import { useEffect, useMemo, useState } from 'react';
import { useScreenActive } from './app-navigation';
import {
  barLabel,
  compact,
  dayText,
  NetworkDemandBars,
} from './network-demand-bars';
import { Choice, num } from './shared';
import { startChartPolling } from '@/lib/chart-polling';
import { modelColor } from '@/lib/model-earnings';
import { distinctLabels } from '@/lib/model-label';
import { usePageVisible } from '@/lib/use-page-visibility';
import {
  ALL,
  biggestMove,
  DEMAND_MEASURES,
  DEMAND_RANGES,
  demandHeadline,
  demandLines,
  demandNotes,
  demandSeries,
  historyLine,
  modelsGapNote,
  rangeLine,
  lineTotal,
  MOVE_MIN,
  readNetworkDemand,
  totalsWeek,
  trimEmptyStart,
  type DemandMeasure,
  type DemandRange,
  type NetworkDemand,
  type OlderFile,
} from '@/lib/network-demand';
import './network-demand.css';

/** The footnote on the older file's hours, naming the models whose counts there differ. */
function olderText(older: OlderFile, label: (id: string) => string) {
  const names = older.models.map(label);
  const which = names.length
    ? ` for ${names.slice(0, -1).join(', ')}${names.length > 1 ? ' and ' : ''}${names[names.length - 1]}`
    : '';
  const until = barLabel('hour', { from: older.until, to: older.until });
  return `In requests, the hours before ${until} come from Darkbloom’s older file, whose counts${which} do not match this one’s, so a dashed line marks where the two meet.`;
}

export function NetworkDemandPanel({ paused }: { paused: boolean }) {
  const [range, setRange] = useState<DemandRange>('all'),
    [measure, setMeasure] = useState<DemandMeasure>('requests'),
    [picked, setPicked] = useState<number | null>(null);
  const [saved, setSaved] = useState<{
    range: DemandRange;
    measure: DemandMeasure;
    data: NetworkDemand;
  } | null>(null);
  const [failure, setFailure] = useState('');
  const active = useScreenActive(),
    visible = usePageVisible();
  useEffect(() => setPicked(null), [range, measure]);
  useEffect(() => {
    if (
      !active ||
      !visible ||
      (paused && saved?.range === range && saved.measure === measure)
    )
      return;
    return startChartPolling({
      load: async (signal) => {
        const res = await fetch(
          `/api/network/supply-demand?range=${range}&measure=${measure}`,
          { signal, cache: 'no-store' },
        );
        if (!res.ok) throw Error('Network demand is unavailable.');
        return readNetworkDemand(await res.json());
      },
      onValue: (data) => {
        setSaved({ range, measure, data });
        setFailure('');
      },
      onError: (e) => setFailure(e.message),
      intervalMs: 300000,
      repeat: !paused,
    });
  }, [range, measure, paused, active, visible]);
  const data =
    saved?.range === range && saved.measure === measure ? saved.data : null;
  const view = useMemo(() => {
    if (!data) return null;
    const shown = trimEmptyStart(data);
    const label = distinctLabels(data.models);
    const { series, rows, rest } = demandSeries(
      shown,
      label,
      (id) => modelColor(id),
      'var(--c-899da8)',
    );
    return {
      label,
      shown,
      rest,
      // the whole network's totals where this Mac saved them; the older file's dashed break then
      // no longer applies to the first row, which does not come from it
      older:
        data.older && shown.totals ? { ...data.older, all: false } : data.older,
      lines: demandLines(
        series,
        rows,
        {
          id: ALL,
          label: shown.totals ? 'Whole network' : 'All models',
          color: 'var(--text-2)',
        },
        shown.totals?.values ?? null,
      ),
    };
  }, [data]);
  const hasData = !!data?.buckets.some((b) => Object.keys(b.values).length);
  const allWeek = totalsWeek(data?.totals ?? null) ?? data?.week ?? null;
  const headline = demandHeadline(allWeek);
  const history = data ? historyLine(data, dayText) : '';
  const move = view
    ? biggestMove(data?.week ?? null, view.label, MOVE_MIN[measure])
    : null;
  const notes = demandNotes(
    {
      totals: data?.totals ?? null,
      coverageStart: data?.coverageStart ?? null,
    },
    dayText,
  );
  const buckets = view?.shown.buckets ?? [];
  const gap = data ? modelsGapNote(data, buckets[0]?.from, dayText) : '';
  const chosen = picked !== null && picked < buckets.length ? picked : null;
  const total = view ? lineTotal(view.lines[0].values, chosen) : null;
  const bucket = chosen !== null ? buckets[chosen] : undefined;
  return (
    <section
      className="panel network-demand"
      id="network-demand"
      aria-label="Network demand"
    >
      <div className="panel-heading">
        <div>
          <h2>Network demand</h2>
        </div>
        <div className="chart-toolbar">
          <Choice
            label="Network demand measure"
            value={measure}
            onChange={(v) => setMeasure(v as DemandMeasure)}
            options={DEMAND_MEASURES.map((m) => ({ ...m }))}
          />
          <Choice
            label="Network demand period"
            value={range}
            onChange={(v) => setRange(v as DemandRange)}
            options={DEMAND_RANGES.map((r) => ({ ...r }))}
          />
        </div>
      </div>
      {headline && (
        <p className="network-demand-answer" data-tone={headline.tone}>
          {headline.text}
        </p>
      )}
      {move && <p className="footnote network-demand-move">{move}</p>}
      {failure && (
        <p className="notice" role="status">
          {failure} {data ? 'Showing the last loaded report.' : ''}{' '}
          {paused ? 'Resume to retry.' : 'Retrying automatically.'}
        </p>
      )}
      {!data && !failure && (
        <p className="muted" role="status">
          Reading Darkbloom’s demand by model…
        </p>
      )}
      {data && !hasData && (
        <div className="contribution-empty">
          <strong>No demand recorded yet</strong>
          <span>
            Darkbloom publishes it hourly. The first hours appear here within
            ten minutes of being online.
          </span>
        </div>
      )}
      {data && view && hasData && (
        <>
          <p className="contribution-note network-demand-range">
            <strong>
              {rangeLine(measure, view.shown.unit, buckets, dayText)}
            </strong>
          </p>
          {history && <p className="footnote">{history}</p>}
          {gap && <p className="footnote">{gap}</p>}
          <p className="footnote">
            Each row is on its own scale. Tap a bar to compare that moment, or a
            model’s name to see Darkbloom’s last 24 hours for it.
          </p>
          <div className="contribution-inspection">
            <span>
              {bucket ? (
                <>
                  <strong>{barLabel(view.shown.unit, bucket)}</strong> ·{' '}
                  {total === null
                    ? 'no reading'
                    : `${num(total, 0)} ${measure}`}
                  {bucket.partial ? ' · partial' : ''}
                </>
              ) : (
                <>
                  <strong>{compact(total ?? 0)}</strong> {measure} ·{' '}
                  {data.range === '24h'
                    ? 'last 24 hours'
                    : `${dayText(buckets[0].from)} to ${dayText(buckets[buckets.length - 1].to - 1)}`}
                </>
              )}
            </span>
            {bucket && (
              <button type="button" onClick={() => setPicked(null)}>
                Whole period
              </button>
            )}
          </div>
          <NetworkDemandBars
            lines={view.lines}
            buckets={buckets}
            unit={view.shown.unit}
            measure={measure}
            picked={chosen}
            onPick={setPicked}
            week={data.week}
            allWeek={allWeek}
            rest={view.rest}
            older={view.older}
            facts={data.facts}
          />
          <details className="weekly-method">
            <summary>About these numbers</summary>
            <p className="footnote">{notes.count}</p>
            <p className="footnote">{notes.first}</p>
            <p className="footnote">
              Needs machines and Crowded are Darkbloom’s labels for the last 24
              hours: Needs machines when requests found no free machine or most
              machines were busy, Crowded when almost none were busy. They are
              about machines, not pay.
            </p>
            {view.older && (
              <p className="footnote">{olderText(view.older, view.label)}</p>
            )}
            <p className="footnote">{notes.gaps}</p>
            <p className="footnote">{notes.keep}</p>
          </details>
        </>
      )}
    </section>
  );
}
