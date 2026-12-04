'use client';
import { useEffect, useMemo, useState } from 'react';
import { ArrowUpRight, Check } from 'lucide-react';
import { useAppNavigation } from './app-navigation';
import { shortModel } from './shared';
import { SourceTag } from './source-tag';
import { Chance, Evidence } from './advisor';
import { useAutopilotView } from './autopilot-card';
import { startChartPolling } from '@/lib/chart-polling';
import { readManager } from '@/lib/optimizer-manager';
import { adviceWords } from '@/lib/advisor';
import { verdictLine, type VerdictFigure } from '@/lib/verdict-line';
import './verdict-line.css';

/** The live Manager view, from the light run view (native/collector.py run_view). */
function useManagerRaw(active: boolean) {
  const [raw, setRaw] = useState<unknown>(null);
  useEffect(() => {
    if (!active) return;
    return startChartPolling({
      issueContext: 'models',
      load: async (signal) => {
        const end = Math.floor(Date.now() / 1000);
        const r = await fetch(`/api/optimizer?from=${end - 3600}&to=${end}&view=run`, {
          signal,
          cache: 'no-store',
        });
        if (!r.ok) throw Error('Manager status unavailable');
        const value = (await r.json()) as {
          demandAuto?: { manager?: unknown };
        };
        return value?.demandAuto?.manager ?? null;
      },
      onValue: setRaw,
      onError: () => {},
      intervalMs: 30000,
    });
  }, [active]);
  return raw;
}

function Tag({ figure }: { figure: VerdictFigure }) {
  if (figure.step)
    return (
      <SourceTag
        source={figure.step}
        title={`${figure.name} · ${figure.pay}`}
        className="verdict-tag"
      />
    );
  return figure.label ? (
    <span className="verdict-tag verdict-tag-plain">{figure.label}</span>
  ) : null;
}

/** Under the status line on the Overview (lib/verdict-line.ts). */
export function VerdictLine({ active }: { active: boolean }) {
  const { navigate } = useAppNavigation();
  const raw = useManagerRaw(active);
  const [autopilot] = useAutopilotView(active);
  const [open, setOpen] = useState(false);
  const view = useMemo(() => readManager(raw), [raw]);
  const enrolled = !!autopilot?.enrolled && autopilot.phase === 'active';
  const verdict = verdictLine(view, shortModel, enrolled);
  if (!verdict || !view) return null;
  // The evidence is the advisor's (the same bars as on Control): the call's model and what it is
  // weighed against, the running one included.
  const advice = view.recommended?.advice ?? null;
  const why = open && advice && (
    <div className="verdict-why">
      <Evidence advice={advice} label={shortModel} />
    </div>
  );
  const whyButton = (className: string) =>
    advice && (
      <button
        type="button"
        className={className}
        aria-expanded={open}
        onClick={() => setOpen((o) => !o)}
      >
        {open ? 'Hide why' : 'Why ›'}
      </button>
    );

  if (verdict.mode === 'recommended')
    return (
      <div className="verdict-quiet">
        <p>
          <span>Manager · {verdict.text}</span>
          {verdict.figure && <Tag figure={verdict.figure} />}
          {whyButton('text-link')}
        </p>
        {why}
      </div>
    );

  return (
    <section className={`verdict-card is-${verdict.kind}`} aria-label="Which model to run">
      <div className="verdict-row">
        <span className="verdict-icon" aria-hidden="true">
          {verdict.kind === 'stay' ? <Check size={18} /> : <ArrowUpRight size={18} />}
        </span>
        <div className="verdict-main">
          <p className="verdict-say">
            {verdict.title} <b>{verdict.model}</b>
            {verdict.gain && ` · ${verdict.gain}`}
          </p>
          <p className="verdict-sub">
            <span>{verdict.best.pay}</span>
            <Tag figure={verdict.best} />
            {verdict.serving && (
              <>
                <span>vs {verdict.serving.pay} now</span>
                <Tag figure={verdict.serving} />
              </>
            )}
            {verdict.kind === 'stay' && (
              <span>· {adviceWords(verdict.advice, shortModel).sub}</span>
            )}
            <Chance advice={verdict.advice} />
          </p>
        </div>
        <div className="verdict-actions">
          {verdict.action && (
            <button
              type="button"
              className="verdict-btn is-primary"
              onClick={() => navigate('now')}
            >
              {verdict.action}
            </button>
          )}
          {whyButton('verdict-btn')}
        </div>
      </div>
      {why}
    </section>
  );
}
