'use client';
import './accuracy-card.css';
import { useEffect, useState } from 'react';
import { usePageVisible } from '@/lib/use-page-visibility';
import {
  accuracyView,
  inTen,
  RANGE_GOAL,
  validAccuracy,
  type AccuracyStatus,
} from '@/lib/accuracy-card';

// The service rescores once a UTC day; the app refreshes its shared file every ~30 min.
const POLL_MS = 600_000;

function Dots({ on, goal }: { on: number; goal?: number }) {
  return (
    <div className="acc-dots" aria-hidden="true">
      {Array.from({ length: 10 }, (_, i) => (
        <i
          key={i}
          className={`${i < on ? 'on' : ''}${goal === i + 1 ? ' goal' : ''}`}
        />
      ))}
    </div>
  );
}

function Bars({ lit }: { lit: number }) {
  return (
    <svg
      className="acc-bars"
      width="15"
      height="14"
      viewBox="0 0 15 14"
      aria-hidden="true"
    >
      {[5, 8, 11, 14].map((h, i) => (
        <rect
          key={h}
          x={i * 4}
          y={14 - h}
          width="3"
          height={h}
          rx="1"
          className={i < lit ? 'on' : 'off'}
        />
      ))}
    </svg>
  );
}

/** "How often we're right" (Manager screen): BloomGauge's own score for Macs like this one. */
export function AccuracyCard({ active }: { active: boolean }) {
  const visible = usePageVisible();
  const [status, setStatus] = useState<AccuracyStatus | null>(null);
  useEffect(() => {
    if (!active || !visible) return;
    let stop = false;
    const load = async () => {
      try {
        const r = await fetch('/api/accuracy', { cache: 'no-store' });
        const v: unknown = await r.json();
        if (!stop && r.ok && validAccuracy(v)) setStatus(v);
      } catch {
        // keeps the last answer
      }
    };
    void load();
    const timer = window.setInterval(load, POLL_MS);
    return () => {
      stop = true;
      window.clearInterval(timer);
    };
  }, [active, visible]);
  const v = accuracyView(status);
  return (
    <section
      className="panel std-card acc-card"
      aria-label="How often we're right"
    >
      <div className="acc-head">
        <h2 className="std-card-title">How often we’re right</h2>
        {(v.kind === 'scored' || v.kind === 'thin') && (
          <span className="acc-pill">{v.pill}</span>
        )}
      </div>
      {v.kind === 'loading' && <p className="acc-empty">Loading…</p>}
      {v.kind === 'no-file' && (
        <p className="acc-empty">
          Scores come with the shared pay file, rebuilt once a day. None
          downloaded yet.
        </p>
      )}
      {v.kind === 'thin' && (
        <>
          <p className="acc-empty">
            Not enough evidence yet. We score a Mac type once 5 or more Macs
            like yours, or 3 with the same chip, have 40 scored hours.
          </p>
          <div className="acc-ev">
            <Bars lit={0} />
            <span>
              Sharing your pay helps every Mac like yours get a score.
            </span>
          </div>
        </>
      )}
      {v.kind === 'scored' && (
        <>
          {v.pick && (
            <>
              <div
                className="acc-metric"
                data-tone={inTen(v.pick.hit) >= RANGE_GOAL ? 'good' : 'warn'}
              >
                <span className="acc-name">Picked the best-paying model</span>
                <span className="acc-big">{inTen(v.pick.hit)} in 10</span>
                <Dots on={inTen(v.pick.hit)} />
                <span className="acc-sub">
                  Staying on one model was right {inTen(v.pick.stay)} in 10
                  hours.
                </span>
              </div>
              <div className="acc-metric">
                <span className="acc-name">Cost of a wrong pick</span>
                <span className="acc-big">{v.pick.lost.toFixed(1)}¢/h</span>
                <span className="acc-sub">
                  Average gap to the best model, which paid{' '}
                  {v.pick.best.toFixed(1)}¢/h. Includes the 2 min a switch
                  takes.
                </span>
              </div>
            </>
          )}
          {!v.pick && (
            <p className="acc-empty">
              Best pick isn’t scored yet: Macs like yours rarely run two models
              in the same hour.
            </p>
          )}
          {v.range && (
            <div
              className="acc-metric"
              data-tone={inTen(v.range.held) >= RANGE_GOAL ? 'good' : 'warn'}
            >
              <span className="acc-name">Pay landed in the range shown</span>
              <span className="acc-big">{inTen(v.range.held)} in 10</span>
              <Dots on={inTen(v.range.held)} goal={RANGE_GOAL} />
              <span className="acc-sub">
                Goal is {RANGE_GOAL} in 10 (ringed dot).
              </span>
            </div>
          )}
          <div className="acc-ev">
            <Bars lit={v.bars} />
            <span>
              From {v.macs} {v.who} · {v.hours} scored hours · last {v.days}{' '}
              {v.days === 1 ? 'day' : 'days'}
            </span>
          </div>
        </>
      )}
    </section>
  );
}
