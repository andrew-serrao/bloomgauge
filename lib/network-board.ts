// Analysis › Network (1.63): /api/network/board (native/network_board.py), every listed model's
// price per token now and a week ago, and the network's last day; plus the readings the tab
// builds from it. Andrew, Oct 19: "the pay per token is easier to understand, not just for the
// current model too".

export type ModelPrice = {
  model: string;
  inputUSDPerMillion: number;
  outputUSDPerMillion: number;
  weekAgo: { inputUSDPerMillion: number; outputUSDPerMillion: number } | null;
};
export type NetworkDay = {
  requests: number | null;
  promptTokens: number | null;
  outputTokens: number | null;
  coveredSeconds: number;
};
export type NetworkBoard = {
  prices: { at: number | null; fresh: boolean; models: ModelPrice[] };
  day: NetworkDay;
};

const usd = (v: unknown): v is number =>
  typeof v === 'number' && Number.isFinite(v) && v >= 0;
const count = (v: unknown): number | null => (usd(v) ? v : null);

/** The endpoint's answer, or null when it isn't one; a malformed model row is left out. */
export function readNetworkBoard(value: unknown): NetworkBoard | null {
  const v = value as Record<string, unknown> | null;
  if (!v || typeof v !== 'object') return null;
  const p = v.prices as Record<string, unknown> | null,
    d = v.day as Record<string, unknown> | null;
  if (!p || typeof p !== 'object' || !Array.isArray(p.models)) return null;
  if (!d || typeof d !== 'object') return null;
  const models: ModelPrice[] = [];
  for (const m of p.models as Record<string, unknown>[]) {
    if (
      !m ||
      typeof m.model !== 'string' ||
      !usd(m.inputUSDPerMillion) ||
      !usd(m.outputUSDPerMillion)
    )
      continue;
    const w = m.weekAgo as Record<string, unknown> | null;
    models.push({
      model: m.model,
      inputUSDPerMillion: m.inputUSDPerMillion,
      outputUSDPerMillion: m.outputUSDPerMillion,
      weekAgo:
        w && usd(w.inputUSDPerMillion) && usd(w.outputUSDPerMillion)
          ? {
              inputUSDPerMillion: w.inputUSDPerMillion,
              outputUSDPerMillion: w.outputUSDPerMillion,
            }
          : null,
    });
  }
  return {
    prices: {
      at: usd(p.at) ? p.at : null,
      fresh: p.fresh === true,
      models,
    },
    day: {
      requests: count(d.requests),
      promptTokens: count(d.promptTokens),
      outputTokens: count(d.outputTokens),
      coveredSeconds: count(d.coveredSeconds) ?? 0,
    },
  };
}

/** "10×", "2.5×": how many times one price is another. */
export function timesText(ratio: number): string {
  return `${ratio >= 10 ? Math.round(ratio) : Math.round(ratio * 10) / 10}×`;
}

/** The headline for What each model pays: which model has the highest output price, said as a
 * price per word and never as pay (the 1.62 review: "Qwen pays 10× Gemma" read as "switch to
 * Qwen" while Models said Gemma pays this Mac best). What a Mac earns per hour is on Models. */
export function priceHeadline(
  models: ModelPrice[],
  serving: string | null,
  label: (id: string) => string,
): string | null {
  if (models.length < 2) return null;
  const top = [...models].sort(
    (a, b) => b.outputUSDPerMillion - a.outputUSDPerMillion,
  )[0];
  if (!top.outputUSDPerMillion) return null;
  return `Per word written, ${label(top.model)} has the highest price${
    top.model === serving ? ', and this Mac serves it' : ''
  }.`;
}

/** Network's model names: the app's one short name (Models and the home's) for the model this
 * Mac serves; another listed id that would read the same keeps its quantization ("Gemma 4 26B
 * 8-bit"), or its id when it has none. Every other name as `distinct` gives it. */
export function networkLabels(
  serving: string | null,
  label: (id: string) => string,
  distinct: (id: string) => string,
): (id: string) => string {
  return (id: string) => {
    if (id === serving) return label(id);
    const name = distinct(id);
    return serving && name === label(serving)
      ? id.slice(id.lastIndexOf('/') + 1)
      : name;
  };
}

/** A price's move over the week, when it moved by at least 1%: 'up', 'down', or null. */
export function weekMove(m: ModelPrice): 'up' | 'down' | null {
  const before = m.weekAgo?.outputUSDPerMillion;
  if (before == null || before <= 0) return null;
  const change = m.outputUSDPerMillion / before - 1;
  return Math.abs(change) < 0.01 ? null : change > 0 ? 'up' : 'down';
}

/** This Mac's fastest measured output speed for the model (tokens a second) times the output
 * price, in USD an hour. Neither a cap nor a forecast (Oct 29 replay: 3 in 10 real hours beat
 * it, and network load didn't make it predict hours better); null without both. */
export function busyHourUSD(
  tokensPerSecond: number | null | undefined,
  outputUSDPerMillion: number | null | undefined,
): number | null {
  if (
    tokensPerSecond == null ||
    outputUSDPerMillion == null ||
    !Number.isFinite(tokensPerSecond) ||
    !Number.isFinite(outputUSDPerMillion) ||
    tokensPerSecond <= 0
  )
    return null;
  return (tokensPerSecond * 3600 * outputUSDPerMillion) / 1e6;
}

/** "4.31M", "11.5B", "669k": a network count, short (one "k" case across Analysis). */
export function shortCount(v: number | null | undefined): string {
  if (v == null || !Number.isFinite(v)) return '—';
  const units: [number, string][] = [
    [1e12, 'T'],
    [1e9, 'B'],
    [1e6, 'M'],
    [1e3, 'k'],
  ];
  for (const [size, unit] of units)
    if (Math.abs(v) >= size) {
      const n = v / size;
      return `${n >= 100 ? Math.round(n) : n >= 10 ? n.toFixed(1) : n.toFixed(2)}${unit}`;
    }
  return String(Math.round(v));
}
