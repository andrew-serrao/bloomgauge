'use client';
import { useEffect, useRef, useState } from 'react';
import {
  BAR_MAX,
  BAR_TICKS,
  barPosition,
  CHIP_LABEL,
  pressureText,
  thresholdText,
  zoneGaps,
  zoneLabel,
  zoneSegments,
  type Zone,
  type Zones,
} from '@/lib/pay-zones';
import { typicalGroupText } from '@/lib/typical-mac';
import './pay-zone-gaps.css';

/** A position on the shared demand scale (0 at 0, ~65% at 1, 100% at 4). */
export const pct = (p: number) => `${(barPosition(p) * 100).toFixed(2)}%`;

/** Where a rule switches, comes back and where the Manager would switch (Switch rules). */
export type BarMarkers = {
  switchAt?: number | null;
  backBelow?: number | null;
  manager?: number | null;
};

/** One model's demand bar: its pay zones (Fair / Good / Great on the one yardstick,
 * lib/pay-zones.ts viewYardstick, on the Model demand card and on Switch rules alike), a stripe
 * where there is no data (a tap or focus says why, zoneGaps), the reading now and the usual level
 * at this hour, and under it the usual range this week (lib/usual-range.ts). Shared by the Model
 * demand card (demand-glance.tsx) and Switch rules (switch-rules-row.tsx), which adds the rule's
 * switch and return points and the Manager's own point. A same-chip row is drawn gray. */
export function ZoneBar({
  zones,
  pressure,
  usual,
  source,
  markers,
  range,
}: {
  zones: Zones;
  pressure: number | null;
  usual: number | null;
  source: string;
  markers?: BarMarkers;
  /** Where the model sat in 9 of 10 hours this week; left out when not known. */
  range?: { lo: number; hi: number } | null;
}) {
  const segments = zoneSegments(zones);
  const gaps = zoneGaps(zones);
  const { switchAt, backBelow, manager } = markers ?? {};
  // The gap whose reason shows under the bar: a tap, or keyboard focus. Escape, a tap elsewhere
  // or leaving the gap closes it (as the ⓘ's text does, info-tip.tsx).
  const [open, setOpen] = useState<number | null>(null);
  const root = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (open == null) return;
    const away = (event: Event) => {
      if (!root.current?.contains(event.target as Node)) setOpen(null);
    };
    const key = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setOpen(null);
    };
    document.addEventListener('pointerdown', away);
    document.addEventListener('keydown', key);
    return () => {
      document.removeEventListener('pointerdown', away);
      document.removeEventListener('keydown', key);
    };
  }, [open]);
  const reason = open != null ? gaps[open] : undefined;
  return (
    <div className="pay-zone-barwrap" ref={root}>
      <div
        className="pay-zone-bar"
        data-kind={zones.kind}
        data-source={zones.source}
        data-range={range ? '' : undefined}
        data-markers={markers ? '' : undefined}
        // Buttons inside an image are not exposed: a bar with gaps is a group of its own text.
        role={gaps.length ? 'group' : 'img'}
        aria-label={[
          pressure != null
            ? `Now ${pressureText(pressure)} per warm Mac`
            : 'No reading now',
          thresholdText(zones),
          usual != null ? `usually ${pressureText(usual)} at this hour` : null,
          range
            ? `between ${pressureText(range.lo)} and ${pressureText(range.hi)} in 9 of 10 hours this week`
            : null,
          switchAt != null ? `switches at ${pressureText(switchAt)}` : null,
          backBelow != null
            ? `comes back below ${pressureText(backBelow)}`
            : null,
          manager != null
            ? `the Manager’s own point ${pressureText(manager)}`
            : null,
          zones.source === 'chip' ? CHIP_LABEL : null,
          `zones from ${source}`,
        ]
          .filter(Boolean)
          .join('; ')}
      >
        {segments.map((s) => (
          <i
            key={s.zone}
            className="pay-zone-segment"
            data-zone={s.zone}
            style={{
              left: pct(s.from),
              width: `calc(${pct(s.to)} - ${pct(s.from)})`,
            }}
          />
        ))}
        {zones.beyond?.map((s) => (
          <i
            key={`beyond-${s.from}`}
            className="pay-zone-segment"
            data-zone={s.zone}
            data-beyond=""
            title={beyondText(s, zones.beyondCell)}
            style={{
              left: pct(s.from),
              width: `calc(${pct(s.to)} - ${pct(s.from)})`,
            }}
          />
        ))}
        {gaps.map((g, i) => (
          <button
            key={`${g.from}-${g.why}`}
            type="button"
            className="pay-zone-segment pay-zone-gap"
            data-zone="nodata"
            data-whole={g.why === 'norow' ? '' : undefined}
            data-end={i === gaps.length - 1 ? '' : undefined}
            data-open={open === i ? '' : undefined}
            style={{
              left: pct(g.from),
              width: `calc(${pct(g.to)} - ${pct(g.from)})`,
            }}
            title={g.text}
            aria-label={g.text}
            // A tap or click toggles; Enter on a gap keyboard focus has just shown keeps it
            // shown (Escape closes).
            onClick={(event) =>
              setOpen(
                open === i && !event.currentTarget.matches(':focus-visible')
                  ? null
                  : i,
              )
            }
            // Keyboard focus shows the reason too; a mouse or touch tap goes through onClick.
            onFocus={(event) => {
              if (event.currentTarget.matches(':focus-visible')) setOpen(i);
            }}
            onBlur={() => setOpen(null)}
          />
        ))}
        {range && (
          <b
            className="pay-zone-range"
            style={{
              left: pct(range.lo),
              width: `calc(${pct(range.hi)} - ${pct(range.lo)})`,
            }}
            title={`Usual range this week: ${pressureText(range.lo)} to ${pressureText(range.hi)}`}
          />
        )}
        {usual != null && (
          <b
            className="pay-zone-usual"
            style={{ left: pct(usual) }}
            title={`Usual at this hour: ${pressureText(usual)}`}
          />
        )}
        {switchAt != null && (
          <b
            className="pay-zone-switch"
            style={{ left: pct(switchAt) }}
            title={`Switch at ${pressureText(switchAt)}`}
          />
        )}
        {backBelow != null && (
          <b
            className="pay-zone-back"
            style={{ left: pct(backBelow) }}
            title={`Back below ${pressureText(backBelow)}`}
          />
        )}
        {manager != null && (
          <b
            className="pay-zone-manager"
            style={{ left: pct(manager) }}
            title={`The Manager’s own point: ${pressureText(manager)}`}
            aria-hidden="true"
          >
            ▲
          </b>
        )}
        {pressure != null && (
          <b
            className="pay-zone-now"
            style={{ left: pct(pressure) }}
            title={`Now: ${pressureText(pressure)}`}
          />
        )}
      </div>
      {reason && (
        // The button's own name says the same: a screen reader needs it once.
        <p className="pay-zone-gap-reason" aria-hidden="true">
          {reason.text}
        </p>
      )}
    </div>
  );
}

/** The key for the markers and shades. `scale`: the demand ticks in words, for a page whose bars
 * have no shared scale under them (Switch rules). */
export function ZoneKey({
  markers = false,
  manager = markers,
  home,
  scale = false,
  vs,
  range = false,
  chip = false,
  compact = false,
  nodata = true,
  beyond = false,
}: {
  /** Switch rules: the switch, return and Manager markers too. */
  markers?: boolean;
  /** …the Manager's own point (not when its demand-spike lane is off in this build). */
  manager?: boolean;
  /** The home model's short name ("Gemma 4"). */
  home?: string;
  scale?: boolean;
  /** What the zones compare with, on its own line under the swatches (lib/pay-zones.ts
   * yardstickText, on Model demand and Switch rules alike: "Good = pays at least a good hour on
   * this Mac (11.20¢/h: better than 3 in 4 hours, all models, last 7 days)"). */
  vs?: string;
  /** Some bar shows the usual range this week. */
  range?: boolean;
  /** Some bar is a same-chip row, drawn gray. */
  chip?: boolean;
  /** The Model demand card's key (1.61): no "Requests per warm Mac:" lead-in (its subtitle says
   * it) and no yardstick line (behind the title's ⓘ); the no-data shade only when a row has one. */
  compact?: boolean;
  /** Some bar has a stripe with nothing to shade; the key names it only then (compact). */
  nodata?: boolean;
  /** Some bar shows Macs like this one's zones past its own loads. */
  beyond?: boolean;
}) {
  return (
    <ul className="pay-zone-key">
      {markers ? (
        <li className="pay-zone-key-title">
          Reading the bars (numbers = Load, requests per Mac serving it):
        </li>
      ) : (
        !scale && !compact && <li>Requests per warm Mac:</li>
      )}
      <li>
        <b className="pay-zone-now" /> now
      </li>
      <li>
        <b className="pay-zone-usual" /> usual at this hour
      </li>
      {range && (
        <li>
          <b className="pay-zone-range" /> usual range this week
        </li>
      )}
      {markers && (
        <>
          <li>
            <b className="pay-zone-switch" /> your switch point
          </li>
          <li>
            <b className="pay-zone-back" /> back to {home ?? 'the Manager’s model'}
          </li>
          {manager && (
            <li>
              <b className="pay-zone-manager">▲</b> the Manager’s own point
            </li>
          )}
        </>
      )}
      {(['quiet', 'fair', 'good', 'great'] as const).map((z) => (
        <li key={z}>
          <i className="pay-zone-swatch" data-zone={z} /> {zoneLabel[z]}
        </li>
      ))}
      {beyond && (
        <li>
          <i className="pay-zone-swatch" data-zone="good" data-beyond="" /> from
          Macs like yours
        </li>
      )}
      {nodata && (
        <li>
          <i className="pay-zone-swatch" data-zone="nodata" /> not enough data
        </li>
      )}
      {chip && (
        <li>
          <i className="pay-zone-swatch" data-zone="chip" /> {CHIP_LABEL}
        </li>
      )}
      {vs && <li className="pay-zone-key-vs">{vs}</li>}
      {scale && (
        <li className="pay-zone-key-scale">
          requests per warm Mac: {[0, ...BAR_TICKS, 4].join(' · ')}
        </li>
      )}
    </ul>
  );
}

/** The demand scale's numbers (requests per warm Mac) at their places on a bar. */
export function ZoneTicks() {
  return (
    <div className="pay-zone-ticks" aria-hidden="true">
      {[0, ...BAR_TICKS, 4].map((t) => (
        <span key={t} style={{ left: pct(t) }}>
          {t}
        </span>
      ))}
    </div>
  );
}

/** One shared scale under the bars, plus the key for the markers and shades. */
export function ZoneScale({
  vs,
  range,
  chip,
  compact,
  nodata,
  beyond,
}: {
  vs?: string;
  range?: boolean;
  chip?: boolean;
  compact?: boolean;
  nodata?: boolean;
  beyond?: boolean;
}) {
  return (
    <div className="pay-zone-scale" aria-hidden="true">
      <ZoneTicks />
      <ZoneKey
        vs={vs}
        range={range}
        chip={chip}
        compact={compact}
        nodata={nodata}
        beyond={beyond}
      />
    </div>
  );
}

/** A faded part's hover: "Load 0.6 to 1: not seen on this Mac. Good on M5 Pro 48 GB Macs." */
function beyondText(
  s: { zone: Zone; from: number; to: number },
  cell: string | null | undefined,
) {
  const place =
    s.to >= BAR_MAX
      ? `Load above ${pressureText(s.from)}`
      : `Load ${pressureText(s.from)} to ${pressureText(s.to)}`;
  const who = cell ? typicalGroupText(cell) : 'Macs like yours';
  return `${place}: not seen on this Mac. ${zoneLabel[s.zone]} on ${who}.`;
}
