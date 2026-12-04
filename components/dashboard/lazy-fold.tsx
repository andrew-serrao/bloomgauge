'use client';
import { useEffect, useState, type ReactNode } from 'react';
import { useRequestedSection } from './app-navigation';
import { FoldRow, StdRows } from './std-rows';
import './analysis-screens.css';

/** Rare detail one tap away (redesign spec §2.9 and §3 Fold): the kit's fold row, which mounts
 * what it holds only once it is opened (a closed fold reads nothing), and opens itself when a
 * link asks for its id (`activity#sessions`, lib/legacy-screens.ts). */
export function LazyFold({
  id,
  label,
  line,
  children,
}: {
  id?: string;
  label: ReactNode;
  /** The one-line summary under the label. */
  line?: ReactNode;
  children: ReactNode;
}) {
  const asked = useRequestedSection(id ?? '');
  const [open, setOpen] = useState(false);
  useEffect(() => {
    if (asked) setOpen(true);
  }, [asked]);
  return (
    <FoldRow
      id={id}
      label={label}
      line={line}
      open={open}
      onToggle={setOpen}
      className="lazy-fold"
    >
      {open && children}
    </FoldRow>
  );
}

/** A card of folds with no title of its own (the More hub's list style): each row names what
 * it opens. */
export function FoldCard({
  label,
  className = '',
  children,
}: {
  /** Names the group for a screen reader. */
  label: string;
  className?: string;
  children: ReactNode;
}) {
  return (
    <section
      className={`panel fold-card ${className}`.trim()}
      aria-label={label}
    >
      <StdRows>{children}</StdRows>
    </section>
  );
}

/** The kit's one segmented control (app/instrument.css `.app-result-toggle`): a few choices
 * side by side, the picked one raised. For a card's metric or view, never a period. */
export function Segmented<T extends string>({
  label,
  value,
  options,
  onChange,
  className = '',
}: {
  label: string;
  value: T;
  options: readonly { value: T; label: string }[];
  onChange: (value: T) => void;
  className?: string;
}) {
  return (
    <div
      className={`app-result-toggle analysis-segmented ${className}`.trim()}
      role="group"
      aria-label={label}
    >
      {options.map((o) => (
        <button
          key={o.value}
          type="button"
          aria-pressed={value === o.value}
          onClick={() => onChange(o.value)}
        >
          {o.label}
        </button>
      ))}
    </div>
  );
}
