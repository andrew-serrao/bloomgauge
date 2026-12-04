'use client';
import { useEffect, useState } from 'react';
import { startChartPolling } from '@/lib/chart-polling';
import { usePageVisible } from '@/lib/use-page-visibility';
import {
  factsLine,
  labelChip,
  readFactsFile,
  type ModelFacts,
} from '@/lib/network-demand';
import { useScreenActive } from './app-navigation';
import './model-facts.css';

/** Each model's last day as Darkbloom published it (GET /api/network/model-facts, 1.64), for the
 * readouts that put a label beside a model. {} until it loads and on an older backend: the
 * readout just shows no label. Read every 5 minutes while the screen shows; the file is
 * published hourly. */
export function useModelFacts(paused = false): Record<string, ModelFacts> {
  const active = useScreenActive(),
    visible = usePageVisible();
  const [facts, setFacts] = useState<Record<string, ModelFacts>>({});
  useEffect(() => {
    if (!active || !visible) return;
    return startChartPolling({
      load: async (signal) => {
        const res = await fetch('/api/network/model-facts', {
          signal,
          cache: 'no-store',
        });
        if (!res.ok) throw Error('Darkbloom’s model labels are unavailable.');
        return readFactsFile(await res.json());
      },
      onValue: setFacts,
      // A label is an extra: a miss leaves the last one and the readout's own numbers.
      onError: () => {},
      intervalMs: 300000,
      repeat: !paused,
    });
  }, [active, visible, paused]);
  return facts;
}

/** Darkbloom's label after a model's name, when it calls for a look (needs machines, crowded).
 * A fact about the model's last day across the network, never a promise of pay. */
export function FactsChip({ facts }: { facts: ModelFacts | undefined }) {
  const chip = labelChip(facts);
  return chip ? (
    <span
      className="model-facts-chip"
      data-tone={chip.tone}
      title="Darkbloom's label for this model over the last 24 hours"
    >
      {chip.text}
    </span>
  ) : null;
}

/** The model's last day in one line (label, turned away, machines busy), or nothing. */
export function FactsText({ facts }: { facts: ModelFacts | undefined }) {
  const line = facts
    ? factsLine(facts, { lead: 'Darkbloom, last 24 hours' })
    : '';
  return line ? <small className="model-facts-line">{line}</small> : null;
}
