'use client';
// The one status light (1.62.2, Andrew Oct 21): a dot and the status label, with its
// explanation on hover, keyboard focus or a tap. It breathes while something is in progress.
// The explanation floats over the page (absolute), so showing it moves nothing. The slot is
// one fixed height and the label never wraps, so a change of state moves nothing either.
import { useEffect, useId, useRef, useState } from 'react';
import type { LiveStatus } from '@/lib/live-status';
import './status-light.css';

export function StatusLight({
  status,
  compact = false,
  className = '',
}: {
  status: LiveStatus;
  /** The few-word label, for a narrow place (the Pulse tile). */
  compact?: boolean;
  className?: string;
}) {
  const id = useId();
  const root = useRef<HTMLSpanElement>(null);
  const [open, setOpen] = useState(false);
  useEffect(() => {
    if (!open) return;
    const away = (event: Event) => {
      if (!root.current?.contains(event.target as Node)) setOpen(false);
    };
    const key = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setOpen(false);
    };
    document.addEventListener('pointerdown', away);
    document.addEventListener('keydown', key);
    return () => {
      document.removeEventListener('pointerdown', away);
      document.removeEventListener('keydown', key);
    };
  }, [open]);
  return (
    <span
      ref={root}
      className={`status-light ${className}`}
      data-tone={status.tone}
      data-live={status.live ? 'true' : undefined}
      data-key={status.key}
      onMouseEnter={() => setOpen(true)}
      onMouseLeave={() => setOpen(false)}
    >
      <button
        type="button"
        className="status-light-button"
        aria-expanded={open}
        aria-describedby={id}
        onClick={() => setOpen((o) => !o)}
      >
        <i aria-hidden="true" />
        <span>{compact ? status.short : status.label}</span>
      </button>
      <span id={id} role="note" className="status-light-text" hidden={!open}>
        {status.explain}
      </span>
    </span>
  );
}
