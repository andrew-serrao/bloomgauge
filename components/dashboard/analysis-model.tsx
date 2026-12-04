'use client';
import type { StepInput } from '@/lib/estimate-source';
import { SourceTag } from './source-tag';
import { loadText } from '@/lib/analysis-compare';
import { centsText } from '@/lib/model-pay';
import { usualRange } from '@/lib/usual-range';
import { Swatch } from './analysis-compare';
import { useHourlyLoads } from './use-hourly-loads';

/** A model's page on Analysis (1.63), its top: the model, and three numbers side by side. Load and
 * Pays now are the Models table's row (Pays now is the Manager's next-hour estimate, its source
 * tagged; the separate Next hour forecast went, Andrew Oct 29: one figure a model); You is the
 * period's. */
export function ModelHead({
  id,
  name,
  serving,
  load,
  nowCents,
  source = null,
  you,
  enabled,
  paused,
}: {
  id: string;
  name: string;
  serving: boolean;
  /** The Models table's Load (last 3 hours), null when it has none. */
  load: number | null;
  /** The Models table's Now, in cents an hour. */
  nowCents: number | null;
  /** Where Pays now comes from (lib/estimate-source.ts); null: no expected pay. */
  source?: StepInput | null;
  /** This Mac's pay in the period, or null with none. */
  you: { usd: number; hours: number; firm: boolean } | null;
  enabled: boolean;
  paused: boolean;
}) {
  const hourly = useHourlyLoads(paused, enabled);
  const now = Date.now() / 1000;
  const usual = usualRange(hourly, id, now, load);
  return (
    <section className="panel analysis-model-head" aria-label={name}>
      <h2>
        <Swatch id={id} />
        {name}
        {serving && <span className="scores-serving">serving</span>}
      </h2>
      <dl className="analysis-model-tiles">
        <div>
          <dt>Load now</dt>
          <dd>{load == null ? '–' : loadText(load)}</dd>
          <small>
            {usual
              ? `usual ${loadText(usual.lo)}–${loadText(usual.hi)}`
              : 'requests per Mac serving it'}
          </small>
        </div>
        <div>
          <dt>Pays now</dt>
          <dd>{nowCents == null ? '–' : `${centsText(nowCents)}/h`}</dd>
          <small>
            {nowCents != null && source ? (
              <SourceTag source={source} title={`${name} · ${centsText(nowCents)}/h`} />
            ) : (
              'estimate for the next hour'
            )}
          </small>
        </div>
        <div>
          <dt>You</dt>
          <dd className={you && !you.firm ? 'rough' : undefined}>
            {you ? `${centsText(you.usd * 100)}/h` : '–'}
          </dd>
          <small>
            {you
              ? `${Math.round(you.hours)} h in the period${you.firm ? '' : ', too few to compare'}`
              : 'no pay in the period'}
          </small>
        </div>
      </dl>
    </section>
  );
}
