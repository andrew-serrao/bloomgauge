'use client';
import './worth-running.css';
import { validEnergy, type EnergyData } from '@/lib/operating-response';
import { worthRunning } from '@/lib/worth-running';
import { useStudy } from './model-research';
import { num } from './shared';

const DAY = { preset: '24h' };
const cph = (v: number | null, sign = false) =>
  v == null
    ? '—'
    : `${sign && v > 0 ? '+' : v < 0 ? '−' : ''}${num(Math.abs(v), 2)}¢/h`;

// More › This Mac: is this Mac's pay worth its electricity? Last 24 h of /api/energy's matched
// minutes (lib/worth-running.ts). Uses the rate set under Energy; no rate, no verdict.
export function WorthRunningCard({ paused }: { paused: boolean }) {
  const { data, error } = useStudy<EnergyData>(
    '/api/energy',
    DAY,
    paused,
    validEnergy,
    60000,
  );
  const w = data ? worthRunning(data) : null;
  const ready = w && w.netCph != null;
  const tone =
    w?.state === 'yes' ? 'good' : w?.state === 'base-only' ? 'warn' : 'bad';
  const verdict = !w
    ? error
      ? 'Energy readings aren’t loaded.'
      : 'Loading…'
    : w.state === 'no-rate'
      ? 'Set your electricity rate under Energy to see this.'
      : w.state === 'warming'
        ? `Needs 1 hour of matched pay and power (${num(w.hours * 60, 0)} min so far).`
        : w.state === 'yes'
          ? `Yes, ${cph(w.netCph, true)}`
          : w.state === 'base-only'
            ? `Only with base reward, ${cph(w.netCph, true)}`
            : `No, ${cph(w.netCph, true)}`;
  const total = ready ? (w.jobCph ?? 0) + Math.max(0, w.baseCph ?? 0) : 0;
  const pct = (v: number) =>
    `${total > 0 ? (Math.max(0, v) / total) * 100 : 0}%`;
  const powerShown = ready ? Math.min(w.powerCph ?? 0, total) : 0;
  return (
    <section
      className="panel research-panel"
      aria-label="Worth running Darkbloom on this Mac?"
    >
      <div className="panel-heading">
        <h2
          className="std-card-title"
          title="Pay this Mac got in the last 24 h, minus what its measured power cost at your rate. Power is read inside the Mac (all activity), so a wall meter reads somewhat higher. Base reward is account-level."
        >
          Worth running?
        </h2>
      </div>
      <p className="worth-verdict" data-tone={ready ? tone : undefined}>
        {verdict}
      </p>
      {ready && (
        <>
          <p className="worth-sub">
            About ${num(Math.abs(w.monthlyUsd ?? 0), 0)} a month
            {(w.monthlyUsd ?? 0) < 0 ? ' lost' : ''} if it runs all day. Jobs
            alone: {cph(w.jobNetCph, true)}.
          </p>
          <div className="worth-bar" aria-hidden="true">
            <i className="job" style={{ width: pct(w.jobCph ?? 0) }} />
            <i
              className="base"
              style={{ width: pct((w.baseCph ?? 0) - powerShown) }}
            />
            <i className="power" style={{ width: pct(powerShown) }} />
          </div>
          <dl className="worth-rows">
            <div>
              <dt>
                <span
                  className="swatch"
                  style={{ background: 'var(--c-82efb5)' }}
                />
                Job pay<small>This Mac · last 24 h</small>
              </dt>
              <dd>{cph(w.jobCph)}</dd>
            </div>
            <div>
              <dt>
                <span
                  className="swatch"
                  style={{ background: 'var(--c-87b9ff)' }}
                />
                Base reward<small>Account · last 24 h</small>
              </dt>
              <dd>{cph(w.baseCph)}</dd>
            </div>
            <div>
              <dt>
                <span
                  className="swatch"
                  style={{ background: 'var(--c-ff999f)' }}
                />
                Power cost
                <small>
                  {num(w.watts, 0)} W measured × {num(w.rateCents, 1)}¢/kWh
                </small>
              </dt>
              <dd>−{cph(w.powerCph)}</dd>
            </div>
            <div className="total">
              <dt>Net</dt>
              <dd>{cph(w.netCph, true)}</dd>
            </div>
          </dl>
          {w.breakEvenCents != null && (
            <p className="card-note">
              Jobs alone break even up to {num(w.breakEvenCents, 0)}¢/kWh. Your
              rate is {num(w.rateCents, 1)}¢.
            </p>
          )}
        </>
      )}
    </section>
  );
}
