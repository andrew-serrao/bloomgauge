'use client';
// The switch readout's one line on Earnings > Overview (1.61 G1): six small dots, what is
// happening, a chevron. It shows only while a switch runs, is held, failed or going back,
// while the model is not ready, and for a short moment after a success; never for a ready
// or checking model. A tap opens Control > Now, where the card has the detail. It reads the
// same shared reading as the card, so the two always agree.
import { ChevronRight } from 'lucide-react';
import { macNow } from '@/lib/switch-readout';
import { useSwitchReadout } from '@/lib/switch-readout-store';
import { holdTogether, readoutStrip } from '@/lib/switch-readout-view';
import { usePageVisible } from '@/lib/use-page-visibility';
import { useAppNavigation, useScreenActive } from './app-navigation';
import { shortModel } from './shared';
import { MiniDots, Tidy, useReadoutClock } from './switch-readout';
import './switch-readout.css';

export function SwitchReadoutStrip() {
  const active = useScreenActive();
  const visible = usePageVisible();
  const reading = useSwitchReadout('strip', active && visible);
  const nowMs = useReadoutClock(active ? reading : null);
  const { navigate } = useAppNavigation();
  if (!active || !reading) return null;
  const strip = readoutStrip(
    reading.readout,
    macNow(reading.readout, reading.receivedAtMs, nowMs),
    { name: shortModel },
  );
  if (!strip) return null;
  return (
    <button
      type="button"
      className="switch-readout-strip"
      data-tone={strip.tone}
      onClick={() => navigate('now')}
    >
      <MiniDots states={strip.states} />
      <span className="rd-strip-text">
        <b>
          <Tidy text={holdTogether(strip.text)} />
        </b>
        <span>{strip.sub}</span>
      </span>
      <ChevronRight aria-hidden="true" />
      <span className="sr-only">Open in Control</span>
    </button>
  );
}
