'use client';
// Overview, under the pulse meter (Andrew, Oct 20): CPU, GPU and power overlaid on one graph,
// like Activity Monitor, newest at the right, last two minutes. CPU and GPU read 0 to 100%;
// power reads 0 to its own scale. Colours are the Hardware card's: CPU purple, GPU blue,
// power gold.
import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import {
  addReading,
  latestValue,
  loadReading,
  LOAD_POINTS,
  type LoadHardware,
  type LoadReading,
} from '@/lib/live-load';
import { powerScaleMax } from '@/lib/power-widgets';
import { num } from './shared';
import './live-load.css';

// Kept outside the card, so the graph keeps its two minutes when the page comes back.
let kept: LoadReading[] = [];

type Series = { field: 'cpu' | 'gpu' | 'watts'; max: number };

function LoadGraph({
  readings,
  series,
}: {
  readings: LoadReading[];
  series: Series[];
}) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const [width, setWidth] = useState(0);
  useLayoutEffect(() => {
    const el = canvas.current;
    if (!el) return;
    const observer = new ResizeObserver(() => setWidth(el.clientWidth));
    observer.observe(el);
    setWidth(el.clientWidth);
    return () => observer.disconnect();
  }, []);
  useEffect(() => {
    const el = canvas.current;
    if (!el || !width) return;
    const height = el.clientHeight;
    const ratio = window.devicePixelRatio || 1;
    el.width = Math.round(width * ratio);
    el.height = Math.round(height * ratio);
    const g = el.getContext('2d');
    if (!g) return;
    g.setTransform(ratio, 0, 0, ratio, 0, 0);
    g.clearRect(0, 0, width, height);
    // The canvas's border colour draws the grid; each series colour is a --load-* property.
    const style = getComputedStyle(el);
    g.strokeStyle = style.borderTopColor;
    g.globalAlpha = 0.5;
    g.lineWidth = 1;
    for (const f of [0.25, 0.5, 0.75]) {
      const y = Math.round(height * f) + 0.5;
      g.beginPath();
      g.moveTo(0, y);
      g.lineTo(width, y);
      g.stroke();
    }
    const step = width / (LOAD_POINTS - 1);
    const start = LOAD_POINTS - readings.length;
    for (const { field, max } of series) {
      const colour = style.getPropertyValue(`--load-${field}`).trim();
      const points: [number, number][] = [];
      readings.forEach((r, i) => {
        const v = r[field];
        if (v == null) return;
        const f = Math.min(1, Math.max(0, v / max));
        points.push([(start + i) * step, height - 1 - f * (height - 3)]);
      });
      if (points.length < 2) continue;
      g.strokeStyle = colour;
      g.globalAlpha = 1;
      g.lineWidth = 1.5;
      g.lineJoin = 'round';
      g.beginPath();
      points.forEach(([x, y], i) => (i ? g.lineTo(x, y) : g.moveTo(x, y)));
      g.stroke();
    }
  }, [readings, series, width]);
  return <canvas ref={canvas} className="live-load-plot" aria-hidden="true" />;
}

export function LiveLoad({
  hardware,
  snapshotAt,
  connected,
  model,
  paused,
}: {
  hardware: LoadHardware | null | undefined;
  snapshotAt: number | null | undefined;
  connected: boolean;
  model?: string | null;
  paused?: boolean;
}) {
  const [readings, setReadings] = useState<LoadReading[]>(kept);
  useEffect(() => {
    setReadings((previous) => {
      const next = addReading(
        previous,
        loadReading(hardware, snapshotAt, connected),
      );
      kept = next;
      return next;
    });
  }, [hardware, snapshotAt, connected]);
  const cpu = latestValue(readings, 'cpu');
  const gpu = latestValue(readings, 'gpu');
  const watts = latestValue(readings, 'watts');
  const wattsMax = powerScaleMax(readings.map((r) => r.watts));
  const legend = [
    {
      field: 'cpu' as const,
      label: 'CPU',
      value: cpu == null ? '—' : `${num(cpu)}%`,
    },
    {
      field: 'gpu' as const,
      label: 'GPU',
      value: gpu == null ? '—' : `${num(gpu)}%`,
    },
    {
      field: 'watts' as const,
      label: 'Power',
      value: watts == null ? '—' : `${num(watts)} W`,
    },
  ];
  const series: Series[] = [
    { field: 'watts', max: wattsMax },
    { field: 'gpu', max: 100 },
    { field: 'cpu', max: 100 },
  ];
  return (
    <section
      className="live-load"
      aria-label="CPU, GPU and power, last 2 minutes"
    >
      <div className="live-load-legend">
        {legend.map((item) => (
          <span key={item.field} className={`is-${item.field}`}>
            <i aria-hidden="true" />
            {item.label} <strong>{item.value}</strong>
          </span>
        ))}
      </div>
      <LoadGraph readings={readings} series={series} />
      <small>
        Last 2 min · top of the graph is 100% for CPU and GPU, {num(wattsMax)} W
        for power
      </small>
    </section>
  );
}
