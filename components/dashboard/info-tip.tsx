'use client';
import { useEffect, useId, useRef, useState, type ReactNode } from 'react';
import { Info } from 'lucide-react';

/**
 * The ⓘ behind which a card's explanations live (TRIM-UI: one line of small text per card,
 * the rest one tap away). A small button opens a popover; the text is always in the page
 * (hidden, so screen readers and tests find it) and shown on click, Enter or Space. Escape,
 * a click elsewhere or leaving the button closes it. Keyboard focus never leaves the button.
 * Safe inside a <label>: tapping it never toggles the label's control.
 */
export function InfoTip({
  label = 'More about this',
  children,
  className = '',
  trigger,
}: {
  /** The button's accessible name. */
  label?: string;
  children: ReactNode;
  className?: string;
  /** What the button shows in place of the ⓘ (the estimate source tag). */
  trigger?: ReactNode;
}) {
  const id = useId();
  const [open, setOpen] = useState(false);
  const root = useRef<HTMLSpanElement>(null);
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
      className={`info-tip ${open ? 'is-open' : ''} ${className}`}
      // Inside a <label> (a switch's name), a tap on the ⓘ or its text must never flip the
      // switch: no label activation from here (links in the text still open).
      onClickCapture={(event) => {
        if (!(event.target as HTMLElement).closest('a')) event.preventDefault();
      }}
    >
      <button
        type="button"
        className={trigger ? 'info-tip-button info-tip-trigger' : 'info-tip-button'}
        aria-label={label}
        aria-expanded={open}
        aria-controls={id}
        onClick={() => setOpen((o) => !o)}
      >
        {trigger ?? <Info size={14} aria-hidden="true" />}
      </button>
      <span id={id} role="note" className="info-tip-text" hidden={!open}>
        {children}
      </span>
    </span>
  );
}
