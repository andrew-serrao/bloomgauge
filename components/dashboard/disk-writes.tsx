'use client';
// More › This Mac › Disk writes: what Darkbloom and this Mac wrote to the SSD in the last 24
// hours, as two bars on one scale. Amber, with one plain line, when Darkbloom's own total is
// over the line (lib/disk-writes.ts; the numbers are native/disk_writes.py's).
import { useEffect, useState } from 'react';
import { startChartPolling } from '@/lib/chart-polling';
import {
  diskWritesView,
  readDiskWrites,
  type DiskWrites,
} from '@/lib/disk-writes';
import { usePageVisible } from '@/lib/use-page-visibility';
import { InfoTip } from './info-tip';
import './disk-writes.css';

export function DiskWritesCard({ active }: { active: boolean }) {
  const [data, setData] = useState<DiskWrites | null>(null);
  const visible = usePageVisible();
  useEffect(() => {
    if (!active || !visible) return;
    return startChartPolling({
      load: async (signal) => {
        const res = await fetch('/api/disk-writes', {
          signal,
          cache: 'no-store',
        });
        if (!res.ok) throw Error('Disk writes are unavailable.');
        const d = readDiskWrites(await res.json());
        if (!d) throw Error('Incomplete disk writes response.');
        return d;
      },
      onValue: setData,
      // A failed read keeps the last answer; the next minute tries again.
      onError: () => {},
      intervalMs: 60000,
      repeat: true,
    });
  }, [active, visible]);
  const view = diskWritesView(data);
  // Not counted here (not a Mac, or a preview) or not heard yet: no card.
  if (!data || view.state === 'unavailable') return null;
  return (
    <section className="panel disk-writes" aria-label="Disk writes">
      <div className="panel-heading">
        <h2 className="std-card-title">
          Disk writes
          <InfoTip label="About disk writes">{view.info}</InfoTip>
        </h2>
        {view.heavy && (
          <small className="std-state" data-tone="warn">
            Heavy
          </small>
        )}
      </div>
      <p className="disk-writes-window">Last 24 hours</p>
      {view.state === 'counting' && (
        <p className="disk-writes-note" role="status">
          Counting…
        </p>
      )}
      {view.rows.map((row) => (
        <div className="meter" key={row.key} data-key={row.key}>
          <div>
            <span>{row.label}</span>
            <strong
              style={
                view.heavy && row.key === 'darkbloom'
                  ? { color: 'var(--warn)' }
                  : undefined
              }
            >
              {row.text}
            </strong>
          </div>
          <div className="meter-track">
            <i
              style={{
                width: `${Math.max(row.share * 100, 1)}%`,
                background:
                  row.key === 'mac'
                    ? 'var(--c-8e9db0)'
                    : view.heavy
                      ? 'var(--warn)'
                      : 'var(--c-87b9ff)',
              }}
            />
          </div>
        </div>
      ))}
      {view.line && (
        <p className="disk-writes-line" role="status">
          {view.line}
        </p>
      )}
      {view.counted && <p className="disk-writes-note">{view.counted}</p>}
    </section>
  );
}
