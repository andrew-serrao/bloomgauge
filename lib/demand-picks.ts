// Demand over time's default lines (JMe, Nov 10: "default the items being plotted to the models
// that are currently being hosted"; Andrew, Nov 11: yes). The models this Mac hosts come first,
// then the network's top models in the range fill up to three. Only models with history in the
// range are picked (a line needs points). The chart is about demand, so the fill is by demand,
// not by pay.
export const DEFAULT_LINES = 3;
export const MAX_LINES = 6;

/** ranked: the range's models, top first (the demand history's order). hosting: this Mac's models. */
export function defaultDemandPicks(
  ranked: readonly string[],
  hosting: readonly string[],
): string[] {
  const has = new Set(ranked);
  const out = [...new Set(hosting)]
    .filter((id) => has.has(id))
    .slice(0, MAX_LINES);
  for (const id of ranked) {
    if (out.length >= DEFAULT_LINES) break;
    if (!out.includes(id)) out.push(id);
  }
  return out;
}
