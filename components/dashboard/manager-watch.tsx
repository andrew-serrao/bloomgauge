'use client';
import { SourceTag } from './source-tag';
import { useEffect, useState } from 'react';
import { LoaderCircle, CircleAlert, Hourglass } from 'lucide-react';
import {
  candidateLines,
  leftText,
  watchCard,
  skippedLines,
  weighedLines,
} from '@/lib/manager-watch';
import type {
  ManagerFollowing,
  ManagerRecommended,
  ManagerWatch,
} from '@/lib/optimizer-manager';
import { InfoTip } from './info-tip';
import './manager-watch.css';

/** Counts down in whole seconds while a clock runs; `now` (seconds) is the last read. */
function useSeconds(running: boolean, read: number) {
  const [ticked, setTicked] = useState<{ read: number; at: number } | null>(
    null,
  );
  useEffect(() => {
    if (!running) return;
    const started = Date.now();
    const id = window.setInterval(
      () =>
        setTicked({
          read,
          at: read + Math.floor((Date.now() - started) / 1000),
        }),
      1000,
    );
    return () => window.clearInterval(id);
  }, [running, read]);
  return ticked && ticked.read === read ? ticked.at : read;
}

/** "Weighing a switch" (1.62, Andrew Oct 20): which model Standard is watching, when it started,
 * and how long is left until it switches, so the Pay now graph and the Manager always agree. The
 * numbers are the Manager's own (lib/manager-watch.ts). */
export function ManagerWatchCard({
  watch,
  home,
  now,
  label,
}: {
  watch: ManagerWatch;
  home: string | null;
  now: number;
  label: (id: string) => string;
}) {
  const ticking = watch.state === 'watching' || watch.state === 'final';
  const clock = useSeconds(ticking, now);
  const card = watchCard(watch, home, clock, label);
  const weighed = candidateLines(watch, label);
  const Icon =
    card.tone === 'watching'
      ? LoaderCircle
      : card.tone === 'warn'
        ? CircleAlert
        : Hourglass;
  return (
    <section
      className={`manager-watch tone-${card.tone}`}
      aria-label="Weighing a switch"
    >
      <div className="manager-watch-head">
        <span className="manager-watch-pill">
          <Icon
            size={13}
            aria-hidden="true"
            className={card.tone === 'watching' ? 'spin' : undefined}
          />
          {card.pill}
        </span>
        {card.left != null && (
          <span
            className="manager-watch-left"
            role="timer"
            aria-label={`${leftText(card.left)} until it switches`}
          >
            {leftText(card.left)}
          </span>
        )}
      </div>
      <strong className="manager-watch-title">{card.title}</strong>
      {card.progress != null && (
        <progress
          className="manager-watch-bar"
          max={100}
          value={Math.round(card.progress * 100)}
          aria-label="Time held against the hold"
        />
      )}
      {(card.started || card.switches) && (
        <div className="manager-watch-times">
          <span>{card.started}</span>
          <span>{card.switches}</span>
        </div>
      )}
      {(card.lead || card.bar) && (
        <dl className="manager-watch-facts">
          {card.lead && (
            <div>
              <dt>Ahead now</dt>
              <dd>{card.lead}</dd>
            </div>
          )}
          {card.bar && (
            <div>
              <dt>Needed (cost plus margin)</dt>
              <dd>{card.bar}</dd>
            </div>
          )}
        </dl>
      )}
      {card.parts && (
        <div className="manager-watch-parts">
          <span className="manager-watch-parts-title">
            The {card.bar} needed is
          </span>
          <dl>
            {card.parts.map((part) => (
              <div key={part.label}>
                <dt>{part.label}</dt>
                <dd>{part.value}</dd>
              </div>
            ))}
          </dl>
        </div>
      )}
      {card.note && (
        <p className="manager-watch-note">
          {card.note}
          {card.noteTip && <InfoTip label="Why?">{card.noteTip}</InfoTip>}
        </p>
      )}
      {weighed && (
        <div className="manager-watch-models">
          <span className="manager-watch-parts-title">
            Weighing {weighed.lines.length} model
            {weighed.lines.length === 1 ? '' : 's'} against {home ? label(home) : 'home'}{' '}
            ({weighed.homePay} now)
          </span>
          <ul>
            {weighed.lines.map((line) => (
              <li key={line.model} className={`tone-${line.tone}`}>
                <span className="manager-watch-model-name">{line.name}</span>
                <span className="manager-watch-model-pay">{line.pay}</span>
                <small>{line.lead}</small>
                <span className="manager-watch-model-state">{line.status}</span>
              </li>
            ))}
          </ul>
        </div>
      )}
    </section>
  );
}

/** "Models weighed" while the Manager runs Recommended (Andrew Oct 27): what Recommended compares
 * each minute, best first after the cost of switching, and the move it is counting down to. */
export function RecommendedWeighedCard({
  recommended,
  following,
  label,
}: {
  recommended: ManagerRecommended | null;
  following: ManagerFollowing | null;
  label: (id: string) => string;
}) {
  const weighed = weighedLines(recommended, following, label);
  if (!weighed) return null;
  const skipped = skippedLines(recommended, label);
  // The one on the Mac is what the others are weighed against: named in the title, not a row.
  const n = weighed.lines.length;
  if (n < 1 && !skipped.length) return null;
  return (
    <section className="manager-watch tone-quiet" aria-label="Models weighed">
      <div className="manager-watch-models">
        <span className="manager-watch-parts-title">
          Weighing {n} model{n === 1 ? '' : 's'}
          {weighed.serving ? ` against ${weighed.serving}` : ''}
          <InfoTip label="How it weighs">
            Best first, by expected pay less the cost of switching over 2
            hours. To replace the standing recommendation, a model has to
            beat it by 25% after that cost (by 87.5% when its estimate comes
            from Macs like yours with under 3 hours of your own pay behind
            it), then stay ahead 15 min before the Manager moves.
          </InfoTip>
        </span>
        <ul>
          {weighed.lines.map((line) => (
            <li key={line.model} className={`tone-${line.tone}`}>
              <span className="manager-watch-model-name">{line.name}</span>
              <span className="manager-watch-model-pay">{line.pay}</span>
              <small>
                {line.step ? (
                  <>
                    {line.range}{' '}
                    <SourceTag
                      source={line.step}
                      title={`${line.name} · ${line.pay}`}
                    />
                  </>
                ) : (
                  line.basis
                )}
              </small>
              <span className="manager-watch-model-state">{line.status}</span>
              <span className="manager-weighed-bar" aria-hidden="true">
                <span style={{ width: `${Math.round(line.share * 100)}%` }} />
              </span>
            </li>
          ))}
        </ul>
        {skipped.length > 0 && (
          <p className="manager-weighed-skipped">
            Not weighed:{' '}
            {skipped.map((s, i) => (
              <span key={s.model}>
                {i > 0 ? '; ' : ''}
                {s.name} {s.pay}{' '}
                {s.step && (
                  <SourceTag source={s.step} title={`${s.name} · ${s.pay}`} />
                )}{' '}
                {s.why}
              </span>
            ))}
          </p>
        )}
      </div>
    </section>
  );
}
