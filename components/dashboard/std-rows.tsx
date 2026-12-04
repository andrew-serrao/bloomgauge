'use client';
import { useId, type ReactNode, type Ref } from 'react';
import { ArrowUpRight, ChevronDown, ChevronRight } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { InfoTip } from './info-tip';
import './std-rows.css';

/* The standard blocks for Control and the rest of the app (1.62 polish, Andrew Oct 19: "a
 * standardization ... buttons in weird places"). One card look with a plain title and at most
 * one ⓘ; inside it, three kinds of rows that always look the same:
 *   SwitchRow: a setting, switch on the right.
 *   ActionRow: something to do now, one outline button on the right.
 *   NavRow: opens another screen, › on the right (redesign spec §3).
 * Each screen keeps one filled button (Confirm or Save); everything else is a row or outline. */

export function StdCard({
  title,
  info,
  infoLabel,
  id,
  className = '',
  children,
}: {
  title: string;
  /** The card's one ⓘ. */
  info?: ReactNode;
  infoLabel?: string;
  id?: string;
  className?: string;
  children: ReactNode;
}) {
  return (
    <section
      id={id}
      className={`panel std-card ${className}`.trim()}
      aria-label={title}
    >
      <h2 className="std-card-title">
        {title}
        {info && (
          <InfoTip label={infoLabel ?? `About ${title.toLowerCase()}`}>
            {info}
          </InfoTip>
        )}
      </h2>
      {children}
    </section>
  );
}

/** The rows of a card, divided by hairlines. */
export function StdRows({
  foot = false,
  label,
  children,
}: {
  /** The rows close a card that shows something else first (a chart, a table): a hairline
   * above them too. */
  foot?: boolean;
  /** Names the group for a screen reader ("Links"). */
  label?: string;
  children: ReactNode;
}) {
  return (
    <div
      className={foot ? 'std-rows std-rows-foot' : 'std-rows'}
      role={label ? 'group' : undefined}
      aria-label={label}
    >
      {children}
    </div>
  );
}

function RowText({ label, line }: { label: ReactNode; line?: ReactNode }) {
  return (
    <span className="std-row-text">
      <strong>{label}</strong>
      {line && <small>{line}</small>}
    </span>
  );
}

/** A setting: what it is, one short line, the switch on the right. `children` (a status line or
 * an inline confirm) shows under the row. */
export function SwitchRow({
  id,
  label,
  line,
  checked,
  disabled = false,
  onChange,
  children,
}: {
  id?: string;
  label: ReactNode;
  line?: ReactNode;
  checked: boolean;
  disabled?: boolean;
  onChange: (on: boolean) => void;
  children?: ReactNode;
}) {
  // The label names its switch by id: an ⓘ in the line is a button too, and must not become
  // the label's control.
  const inputId = useId();
  return (
    <div className="std-row-wrap" id={id}>
      <label className="std-row std-switch-row" htmlFor={inputId}>
        <RowText label={label} line={line} />
        <input
          id={inputId}
          type="checkbox"
          role="switch"
          aria-checked={checked}
          checked={checked}
          disabled={disabled}
          onChange={(event) => onChange(event.target.checked)}
        />
      </label>
      {children && <div className="std-row-more">{children}</div>}
    </div>
  );
}

/** Something to do now: what it does, one short line, one outline button on the right. With no
 * `action` (nothing to do from here yet) the row shows no button. */
export function ActionRow({
  id,
  label,
  line,
  action,
  actionLabel,
  onAction,
  disabled = false,
  busy = false,
  children,
}: {
  id?: string;
  label: ReactNode;
  line?: ReactNode;
  /** The button's word ("Restart", "Test"). */
  action?: string;
  /** The button's full name for screen readers when its word alone is ambiguous
   * ("Restart Darkbloom"). */
  actionLabel?: string;
  onAction?: () => void;
  disabled?: boolean;
  busy?: boolean;
  children?: ReactNode;
}) {
  return (
    <div className="std-row-wrap" id={id}>
      <div className="std-row std-action-row">
        <RowText label={label} line={line} />
        {action && (
          <Button
            variant="outline"
            disabled={disabled || busy}
            aria-busy={busy || undefined}
            aria-label={actionLabel}
            onClick={onAction}
          >
            {action}
          </Button>
        )}
      </div>
      {children && <div className="std-row-more">{children}</div>}
    </div>
  );
}

/** Detail you rarely need, folded under a row: the app's quiet disclosure (`quiet-disclosure`)
 * drawn as a row, chevron on the right. Leave `open` out to let it open and close by itself;
 * pass it with `onToggle` when a link must open it. */
export function FoldRow({
  id,
  label,
  line,
  open,
  onToggle,
  detailsRef,
  className = '',
  children,
}: {
  id?: string;
  label: ReactNode;
  line?: ReactNode;
  open?: boolean;
  onToggle?: (open: boolean) => void;
  detailsRef?: Ref<HTMLDetailsElement>;
  className?: string;
  children: ReactNode;
}) {
  return (
    <details
      id={id}
      ref={detailsRef}
      className={`quiet-disclosure std-fold-row ${className}`.trim()}
      open={open}
      onToggle={(event) => onToggle?.(event.currentTarget.open)}
    >
      <summary className="std-row">
        <RowText label={label} line={line} />
        <ChevronDown size={18} aria-hidden="true" />
      </summary>
      <div className="std-row-more">{children}</div>
    </details>
  );
}

/** Opens another screen or section. */
export function NavRow({
  id,
  label,
  line,
  onClick,
}: {
  id?: string;
  label: ReactNode;
  line?: ReactNode;
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      id={id}
      className="std-row std-nav-row"
      onClick={onClick}
    >
      <RowText label={label} line={line} />
      <ChevronRight size={18} aria-hidden="true" />
    </button>
  );
}

/** Opens a page outside the app (a website, Slack, email) in a new tab: ↗ on the right. */
export function LinkRow({
  label,
  line,
  href,
  onClick,
}: {
  label: ReactNode;
  line?: ReactNode;
  href: string;
  /** Runs as the link opens (a count, or a saved choice). */
  onClick?: () => void;
}) {
  const external = !href.startsWith('mailto:');
  return (
    <a
      className="std-row std-nav-row std-link-row"
      href={href}
      {...(external
        ? {
            target: '_blank',
            rel: 'noopener noreferrer',
            referrerPolicy: 'no-referrer' as const,
          }
        : {})}
      onClick={onClick}
    >
      <RowText label={label} line={line} />
      <ArrowUpRight size={18} aria-hidden="true" />
    </a>
  );
}
