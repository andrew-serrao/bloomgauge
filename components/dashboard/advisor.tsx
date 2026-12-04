// The advisor (lib/advisor.ts, native/advice.py): the Manager's call in one line with how likely
// it pays off; tap for the evidence. Under it, yesterday's calls graded. Mock (Andrew Oct 30):
// https://claude.ai/artifact/PWVVQGUsQAfX6ossUV68tN. The verdict-line thread may restyle the line.
import { useState } from 'react';
import { ArrowRight, Check, ChevronDown, Info } from 'lucide-react';
import {
  CONFIDENCE_WORDS,
  adviceWords,
  callLine,
  chanceBasis,
  dots,
  inTen,
  yesterday,
  yesterdayTitle,
  type Advice,
  type AdviceRow,
  type Call,
} from '@/lib/advisor';
import { centsText } from '@/lib/model-pay';
import { SourceTag } from './source-tag';
import './advisor.css';

const c = (usd: number) => centsText(usd * 100);

export function Chance({ advice }: { advice: Advice }) {
  if (advice.chance == null || !advice.label) return null;
  const filled = dots(advice.label);
  return (
    <span className={`advisor-chance is-${advice.label}`}>
      <span className="advisor-dots" aria-hidden="true">
        {[0, 1, 2].map((i) => (
          <i key={i} className={i < filled ? 'on' : undefined} />
        ))}
      </span>
      {CONFIDENCE_WORDS[advice.label]} · {inTen(advice.chance)}
    </span>
  );
}

function Bar({ row, max, name }: { row: AdviceRow; max: number; name: string }) {
  const at = (v: number) => `${Math.min(100, Math.max(0, (v / max) * 100))}%`;
  const low = row.low ?? row.usdPerHour;
  const high = row.high ?? row.usdPerHour;
  return (
    <li className={row.serving ? 'is-serving' : undefined}>
      <span className="advisor-bar-name">
        {name}
        {row.serving ? ' · running' : ''}
        <SourceTag source={row} title={`${name} · ${c(row.usdPerHour)}/h`} />
      </span>
      <span className="advisor-bar-track" aria-hidden="true">
        <span className="advisor-bar-band" style={{ left: at(low), width: `calc(${at(high)} - ${at(low)})` }} />
        <span className="advisor-bar-dot" style={{ left: at(row.usdPerHour) }} />
      </span>
      <span className="advisor-bar-pay">{c(row.usdPerHour)}/h</span>
    </li>
  );
}

export function Evidence({ advice, label }: { advice: Advice; label: (id: string) => string }) {
  const rows = [advice.model, advice.other].filter((r): r is AdviceRow => !!r);
  // The axis stops at the highest dot x 2, so a wide band runs off the end instead of squashing
  // the dots together.
  const max = Math.max(...rows.map((r) => r.usdPerHour)) * 2 || 1;
  const cost = advice.costUsd ?? 0;
  return (
    <div className="advisor-evidence">
      <small className="advisor-muted">
        Next hour’s pay. Dot: the estimate. Bar: where 8 hours in 10 land. Base reward not included.
      </small>
      <ul className="advisor-bars">
        {rows.map((r) => (
          <Bar key={r.model} row={r} max={max} name={label(r.model)} />
        ))}
      </ul>
      {advice.other && cost > 0 && (
        <p className="advisor-line-small">
          Switching costs about {c(cost)} (the restart until the first paid job, one base-reward
          period and the chance the load fails), spread over 2 h: {c(cost / 2)}/h.
        </p>
      )}
      {advice.chance != null && (
        <>
          <span className="advisor-meter" aria-hidden="true">
            <span style={{ width: `${Math.round(advice.chance * 100)}%` }} />
          </span>
          <p className="advisor-line-small">{chanceBasis(advice)}</p>
        </>
      )}
    </div>
  );
}

export function AdvisorLine({
  advice,
  label,
}: {
  advice: Advice | null;
  label: (id: string) => string;
}) {
  const [open, setOpen] = useState(false);
  if (!advice) return null;
  const words = adviceWords(advice, label);
  const Icon = advice.held ? Info : advice.kind === 'switch' ? ArrowRight : Check;
  return (
    <div className={`advisor is-${advice.kind}${advice.held ? ' is-held' : ''}`}>
      <button
        type="button"
        className="advisor-head"
        aria-expanded={open}
        onClick={() => setOpen(!open)}
      >
        <Icon size={16} aria-hidden="true" className="advisor-icon" />
        <span className="advisor-words">
          <strong>{words.title}</strong>
          <span className="advisor-meta">
            <Chance advice={advice} />
            <small className="advisor-muted">{words.sub}</small>
          </span>
        </span>
        <ChevronDown size={16} aria-hidden="true" className="advisor-chev" />
      </button>
      {open && <Evidence advice={advice} label={label} />}
    </div>
  );
}

export function AdvisorCalls({
  calls,
  now,
  label,
}: {
  calls: Call[];
  now: number;
  label: (id: string) => string;
}) {
  const [open, setOpen] = useState(false);
  const day = yesterday(calls, now);
  const title = yesterdayTitle(day);
  if (!title) return null;
  const total = day.calls.length;
  const share = (n: number) => `${(n / total) * 100}%`;
  return (
    <div className="advisor-calls">
      <button type="button" aria-expanded={open} onClick={() => setOpen(!open)}>
        <strong>{title}</strong>
        {day.none > 0 && <small className="advisor-muted">{day.none} couldn’t be graded</small>}
        <ChevronDown size={14} aria-hidden="true" className="advisor-chev" />
      </button>
      <span className="advisor-split" aria-hidden="true">
        <span className="is-good" style={{ width: share(day.right) }} />
        <span className="is-bad" style={{ width: share(day.graded - day.right) }} />
      </span>
      {open && (
        <ul>
          {day.calls.map((call) => {
            const l = callLine(call, label);
            return (
              <li key={call.at} className={`tone-${l.tone}`}>
                <span className="advisor-calls-at">
                  {new Date(call.at * 1000).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' })}
                </span>
                <span>
                  <span>
                    {l.call}
                    <small className="advisor-muted"> · {inTen(call.chance)}</small>
                  </span>
                  {l.what && <small className="advisor-muted">{l.what}</small>}
                </span>
                <strong>{l.result}</strong>
              </li>
            );
          })}
          <li className="advisor-muted advisor-calls-foot">
            Net counts graded calls only. Each call is judged over the 2 h after it: your pay
            against what the other model paid Macs like yours then, scaled to this Mac.
          </li>
        </ul>
      )}
    </div>
  );
}
