'use client';
import { CheckCircle2, CircleAlert, LoaderCircle } from 'lucide-react';
import { isLive } from '@/lib/switch-readout';
import { useReadoutReading } from '@/lib/switch-readout-store';
import { readoutWarmLine } from '@/lib/switch-readout-view';
import { shortModel } from './shared';

export type Warmup = { status: string; detail: string; model?: string };

export function ModelWarmup({ value }: { value?: Warmup }) {
  // 1.61: while the collector sends a switch readout, this line is its last attempt with
  // its time, or what the switch is doing, and nothing once the model is loaded and
  // counted. The Control card's Now line announces stage changes; this one stays quiet.
  const readout = useReadoutReading()?.readout;
  if (readout) {
    const text = readoutWarmLine(readout, { name: shortModel });
    if (!text) return null;
    const live = isLive(readout.kind);
    return (
      <p className={`model-warmup ${live ? 'warming' : 'waiting'}`}>
        {live ? (
          <LoaderCircle size={16} className="spin" />
        ) : (
          <CircleAlert size={16} />
        )}
        <span>{text}</span>
      </p>
    );
  }
  if (!value) return null;
  const ready = value.status === 'ready';
  const warming = value.status === 'warming';
  return (
    <p
      className={`model-warmup ${ready ? 'ready' : warming ? 'warming' : 'waiting'}`}
      role="status"
    >
      {ready ? (
        <CheckCircle2 size={16} />
      ) : warming ? (
        <LoaderCircle size={16} className="spin" />
      ) : (
        <CircleAlert size={16} />
      )}
      <span>{value.detail}</span>
    </p>
  );
}
