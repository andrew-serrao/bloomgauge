'use client';
// Earnings → Overview: the Power and GPU cards (added from Edit layout) and the power chart.
import { useState } from 'react';
import { Cpu, Plug } from 'lucide-react';
import { validEnergy, type EnergyData } from '@/lib/operating-response';
import {
  averageWatts,
  downsample,
  liveGpu,
  livePower,
  powerScaleMax,
  powerSourceLabel,
  seriesSummary,
  sparkPath,
  type PowerHardware,
} from '@/lib/power-widgets';
import { StudyChart, useStudy } from './model-research';
import { InfoTip } from './info-tip';
import { bounds, num, RangePicker, useHistory, type Range } from './shared';

const POWER_COLOR = 'var(--c-f3c57e)';
const GPU_COLOR = 'var(--c-87b9ff)';
const LAST_HOUR: Range = { preset: '1h' };

// The line is decoration: the card's text says the hour's average.
function Sparkline({
  values,
  max,
  color,
}: {
  values: (number | null | undefined)[];
  max: number;
  color: string;
}) {
  const d = sparkPath(values, { width: 100, height: 28, max });
  return (
    <svg
      className="widget-sparkline"
      viewBox="0 0 100 28"
      preserveAspectRatio="none"
      aria-hidden="true"
    >
      {d && (
        <path
          d={d}
          fill="none"
          stroke={color}
          strokeWidth={1.6}
          strokeLinejoin="round"
          strokeLinecap="round"
          vectorEffect="non-scaling-stroke"
        />
      )}
    </svg>
  );
}

/** Power draw: watts now, and the last hour as a sparkline. */
export function PowerTile({
  hardware,
  snapshotAt,
  connected,
  paused,
  now,
}: {
  hardware: PowerHardware | null | undefined;
  snapshotAt: number | null | undefined;
  connected: boolean;
  paused: boolean;
  /** The page's clock, in seconds. */
  now: number;
}) {
  const { data } = useStudy<EnergyData>(
    '/api/energy',
    LAST_HOUR,
    paused,
    validEnergy,
    60000,
  );
  const reading = livePower({
    hardware,
    snapshotAt,
    connected,
    latest: data?.latest,
    now,
  });
  const values = (data?.samples ?? []).map((s) => s.watts);
  const hour = seriesSummary(values);
  const where = powerSourceLabel(reading.source);
  return (
    <article className="metric power-tile">
      <div className="metric-label">
        <span>Power draw</span>
        <Plug size={18} />
      </div>
      <div className="metric-value">
        {num(reading.watts)}
        <span>W</span>
      </div>
      <Sparkline
        values={values}
        max={powerScaleMax(values)}
        color={POWER_COLOR}
      />
      <p>
        {reading.live ? `Whole Mac${where ? ` · ${where}` : ''}` : 'Waiting'}
        {hour.average != null ? ` · hour avg ${num(hour.average)} W` : ''}
      </p>
    </article>
  );
}

/** GPU use now (and Darkbloom's share when it reports one), the last hour as a sparkline. */
export function GpuTile({
  hardware,
  connected,
  paused,
}: {
  hardware: PowerHardware | null | undefined;
  connected: boolean;
  paused: boolean;
}) {
  const { data } = useHistory(LAST_HOUR, paused, 'hardware');
  const reading = liveGpu(hardware, connected);
  const readings = (data?.samples ?? []).map((s) => s.gpuPercent);
  const hour = seriesSummary(readings);
  const values = downsample(readings, 60);
  return (
    <article className="metric gpu-tile">
      <div className="metric-label">
        <span>GPU use</span>
        <Cpu size={18} />
      </div>
      <div className="metric-value">
        {num(reading.percent)}
        <span>%</span>
      </div>
      <Sparkline values={values} max={100} color={GPU_COLOR} />
      <p>
        {reading.percent == null
          ? 'Waiting'
          : reading.darkbloom != null
            ? `Darkbloom ${num(reading.darkbloom)}% of GPU time`
            : 'Whole GPU, all apps'}
        {hour.average != null ? ` · hour avg ${num(hour.average)}%` : ''}
      </p>
    </article>
  );
}

/** System watts over time, with the same range choices as Earnings history. */
export function PowerHistoryPanel({
  paused,
  hardware,
  snapshotAt,
  connected,
  now,
}: {
  paused: boolean;
  hardware: PowerHardware | null | undefined;
  snapshotAt: number | null | undefined;
  connected: boolean;
  /** The page's clock, in seconds. */
  now: number;
}) {
  const [range, setRange] = useState<Range>({ preset: '24h' });
  const b = bounds(range);
  const { data, error } = useStudy<EnergyData>(
    '/api/energy',
    range,
    paused,
    validEnergy,
    b.end - b.start <= 3600 ? 10000 : 60000,
  );
  const from = data?.from ?? b.start,
    to = data?.to ?? b.end;
  const reading = livePower({
    hardware,
    snapshotAt,
    connected,
    latest: data?.latest,
    now,
  });
  const peak = seriesSummary((data?.samples ?? []).map((s) => s.watts)).peak;
  const average = averageWatts(data?.totals);
  const bucket = Math.round((data?.bucketSeconds ?? 60) / 60);
  return (
    <section className="panel power-history-panel" aria-label="Power over time">
      <div className="panel-heading">
        <div>
          <div className="eyebrow">POWER / THIS MAC</div>
          <h2>
            Power over time
            <InfoTip label="About the power reading" className="align-start">
              The whole Mac’s internal power sensor (every app, not just
              Darkbloom; not a wall meter), {bucket}-minute averages. kWh counts
              only the time BloomGauge was recording. Activity Monitor’s Energy
              Impact and 12 hr Power are relative scores for one app, not watts,
              so they won’t match. Electricity cost is under More → This Mac.
            </InfoTip>
          </h2>
        </div>
        <span className={`status-pill ${reading.live ? 'good' : 'warn'}`}>
          {paused
            ? 'View paused'
            : reading.live
              ? `${num(reading.watts)} W now`
              : 'Waiting / saved'}
        </span>
      </div>
      <div className="chart-toolbar">
        <RangePicker value={range} onChange={setRange} label="Power range" />
      </div>
      {error && (
        <p className="notice" role="status">
          {error} {data ? 'Showing saved values.' : ''}
        </p>
      )}
      <div className="chart-summary">
        <strong>{average == null ? '—' : `${num(average)} W`}</strong>
        <span>
          Average · peak {peak == null ? '—' : `${num(peak)} W`} ·{' '}
          {num(data?.totals.kwh, 3)} kWh
        </span>
      </div>
      <StudyChart
        data={data?.samples ?? []}
        series={[{ key: 'watts', label: 'System power', color: POWER_COLOR }]}
        from={from}
        to={to}
        unit="W"
        height={220}
        syncId="overview-power"
      />
    </section>
  );
}
