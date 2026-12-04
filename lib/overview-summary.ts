// Today's confirmed total for the Pulse card and the phone (the one-sentence Overview summary that
// lived here left in beta 55 and was deleted in 58).
/** Confirmed hourly totals since local midnight (base rewards included). */
export function todayTotal(
  hours: { at: number; usd: number }[] | undefined,
  now: number,
): number | null {
  if (!hours) return null;
  const midnight = new Date(now * 1000);
  midnight.setHours(0, 0, 0, 0);
  const start = midnight.getTime() / 1000;
  return hours
    .filter((h) => h.at >= start && h.at <= now)
    .reduce((sum, h) => sum + h.usd, 0);
}
