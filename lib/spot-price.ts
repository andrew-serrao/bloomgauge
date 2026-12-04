// The spot price: what Darkbloom's public price list pays per token for the model this Mac
// serves, over the last day (Charts → Price), from
// /api/spot-price (native/spot_price.py). Jason Gavris: "It's strange to me to not show the
// price on a market transaction"; Andrew, Oct 6. A price the list doesn't carry reads "—",
// never $0.

export type SpotPriceNow = {
  inputUSDPerMillion: number | null;
  outputUSDPerMillion: number | null;
  at: number | null;
  fresh: boolean;
  status: 'current' | 'stale' | 'unlisted' | 'invalid';
};
export type SpotPricePoint = {
  at: number;
  input: number | null;
  output: number | null;
};
export type SpotPrice = {
  model: string;
  current: SpotPriceNow;
  history: SpotPricePoint[];
  since: number;
  until: number;
};

/** How often the hero and the chart ask again: the list itself refreshes every 15 min. */
export const SPOT_PRICE_POLL_MS = 5 * 60 * 1000;
/** Charts → Price: the ten-minute cells keep a week, so the chart shows it. */
export const SPOT_PRICE_HOURS = 7 * 24;

const price = (v: unknown): number | null =>
  typeof v === 'number' && Number.isFinite(v) && v >= 0 ? v : null;

/** The endpoint's answer, or null when it isn't one. */
export function readSpotPrice(value: unknown): SpotPrice | null {
  const v = value as Record<string, unknown> | null;
  if (!v || typeof v !== 'object' || typeof v.model !== 'string') return null;
  const c = (v.current ?? {}) as Record<string, unknown>;
  const status = (['current', 'stale', 'unlisted', 'invalid'] as const).find(
    (s) => s === c.status,
  );
  const input = price(c.inputUSDPerMillion);
  const output = price(c.outputUSDPerMillion);
  const history: SpotPricePoint[] = [];
  for (const row of Array.isArray(v.history) ? v.history : []) {
    if (!Array.isArray(row) || typeof row[0] !== 'number') continue;
    history.push({ at: row[0], input: price(row[1]), output: price(row[2]) });
  }
  return {
    model: v.model,
    current: {
      // Both or neither: a half-listed price is no price.
      inputUSDPerMillion: input != null && output != null ? input : null,
      outputUSDPerMillion: input != null && output != null ? output : null,
      at: price(c.at),
      fresh: c.fresh === true,
      status: status ?? 'unlisted',
    },
    history: history.sort((a, b) => a.at - b.at),
    since: price(v.since) ?? 0,
    until: price(v.until) ?? 0,
  };
}

/** "$0.042", "$2.20", "$12.50", "$0"; "—" for no price. Small prices keep three decimals so
 * $0.042 and $0.05 don't both read $0.04. `digits` fixes the decimals (an axis reads the
 * same way top to bottom). */
export function priceText(
  usdPerMillion: number | null | undefined,
  digits?: number,
): string {
  if (usdPerMillion == null || !Number.isFinite(usdPerMillion)) return '—';
  if (usdPerMillion === 0 && digits == null) return '$0';
  return `$${usdPerMillion.toFixed(digits ?? (usdPerMillion < 0.1 ? 3 : 2))}`;
}

/** The decimals an axis uses for all its ticks: three when its top is under ten cents. */
export const axisDigits = (top: number) => (top < 0.1 ? 3 : 2);

/** Behind the ⓘ. */
export function priceInfo(
  modelName: string | null,
  now: SpotPriceNow | null | undefined,
): string {
  const who = modelName ?? 'the model this Mac serves';
  const base = `What Darkbloom pays per token for ${who} right now, from the public price list; OpenRouter prices prompt and completion tokens differently.`;
  if (!now || now.status === 'unlisted')
    return `${base} The list doesn't carry a price for ${who} yet.`;
  if (now.status === 'invalid')
    return `${base} The list's entry for ${who} couldn't be read.`;
  if (now.status === 'stale')
    return `${base} The list hasn't refreshed in a while; this is its last reading.`;
  return base;
}
