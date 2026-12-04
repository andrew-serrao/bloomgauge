/**
 * Where a model's pay estimate comes from (Andrew, Oct 29): every estimate of a model's earnings
 * says which step of the fallback ladder (native/expected_pay.py) priced it, ranked by how far
 * each step has missed real pay. The tag is bars (4 = most accurate) and a short name; a tap opens
 * all four steps, the one in use, why the better ones were not there, and each step's typical miss.
 *
 *   1  Your pay                     tier 'own' (with #171, may mix in the group figure: ownWeight)
 *   2  Macs like yours, real pay    tier 'class', basis source 'shared' (Expected.paid)
 *   3  Macs like yours, list price  tier 'class', priced by tokens at list price
 *   4  Network average              tier 'network'; shown, never a reason to switch
 *
 * No React, so it runs under `node --test`.
 */

export type EstimateStep = 1 | 2 | 3 | 4;

/** What a step needs from an estimate. `ownWeight`: the own figure's share when #171 blends steps
 * 1 and 2 (absent or null: own pay alone). */
export type StepInput = {
  tier: "own" | "class" | "network";
  paid: boolean;
  ownWeight?: number | null;
  /** Step 2: how many Macs the shared figure came from (basis macs; null: not known). */
  macs?: number | null;
};

export type StepInfo = {
  step: EstimateStep;
  /** Filled bars, 4 to 1. */
  bars: number;
  /** The tag's words. */
  tag: string;
  /** The step's name in the detail. */
  name: string;
  /** What the figure is made of, one line. */
  how: string;
  /** Not available: why, one line. */
  missing: string;
  /** Typical miss against real pay the next hour (MISS_NOTE). */
  miss: string;
  /** Rank words. */
  rank: string;
};

/** Measured Oct 29 2026 on D1's 38 hours (Oct 28–29), 75 sharing Macs, 11,457 logged estimates:
 * the median of |log(estimate / real pay the next hour)|, as a ratio. Step 1 against this Mac's own
 * next hour (567 cases, all models); steps 2–4 against same chip + memory Macs that hour (68, 276,
 * 34). Step 2 is Gemma only so far. Steps 1 and 2 on the same hours: 1.29x against 1.40x (shared pay
 * audit, 443 Gemma hours), so own pay ranks first. Refresh with each release's readout. */
export const MISS_NOTE =
  "Typically off by: the middle miss between the estimate and real pay the next hour (step 1 against this Mac, steps 2 to 4 against Macs like yours). 75 sharing Macs, Oct 28–29. On the same hours your pay missed less than Macs like yours, so it ranks first.";

export const STEPS: readonly StepInfo[] = [
  {
    step: 1,
    bars: 4,
    tag: "Your pay",
    name: "Your pay",
    how: "What your Mac was paid on this model: its last hour while it runs, else the last 3 and 24 hours.",
    missing: "Not yet: needs 1 hour serving this model.",
    miss: "1.8×",
    rank: "Most accurate",
  },
  {
    step: 2,
    bars: 3,
    tag: "Macs like yours",
    name: "Macs like yours, real pay",
    how: "What Macs with your chip and memory were really paid on it, scaled to how your Mac earns next to them.",
    missing:
      "Not yet: no Macs like yours shared real pay on it in the last 6 hours.",
    miss: "1.5× (Gemma only so far)",
    rank: "2nd, close behind",
  },
  {
    step: 3,
    bars: 2,
    tag: "List price",
    name: "Macs like yours, list price",
    how: "Jobs per hour on Macs like yours × Darkbloom’s list price × the share of list price Macs really get paid.",
    missing: "No demand figures for Macs like yours on it.",
    miss: "2.4×",
    rank: "3rd, rough",
  },
  {
    step: 4,
    bars: 1,
    tag: "Rough",
    name: "Network average",
    how: "What an average loaded Mac on the whole network earns. Shown only: the Manager never switches on it.",
    missing: "",
    miss: "6×",
    rank: "4th, very rough",
  },
];

/** The own figure's share under which the tag says it mixes in Macs like yours. */
export const BLEND_SHOWN_BELOW = 0.9;

export const stepOf = (e: StepInput): EstimateStep =>
  e.tier === "own" ? 1 : e.tier === "class" ? (e.paid ? 2 : 3) : 4;

export const stepInfo = (e: StepInput): StepInfo => STEPS[stepOf(e) - 1];

/** The group's share in a blended own figure, 0 to 1 (0: own pay alone). */
export const groupShare = (e: StepInput) =>
  e.tier === "own" &&
  typeof e.ownWeight === "number" &&
  Number.isFinite(e.ownWeight)
    ? Math.min(1, Math.max(0, 1 - e.ownWeight))
    : 0;

/** Step 2's Macs when under 3 (Andrew, Oct 30: groups of 1 or 2 are used and shown), else null. */
export const fewMacs = (e: StepInput) =>
  stepOf(e) === 2 && typeof e.macs === "number" && e.macs >= 1 && e.macs < 3
    ? e.macs
    : null;

/** "Your pay", "Your pay + Macs like yours", "Macs like yours", "1 Mac like yours", "List price",
 * "Rough". */
export function tagText(e: StepInput): string {
  const info = stepInfo(e);
  const few = fewMacs(e);
  if (few !== null) return few === 1 ? "1 Mac like yours" : "2 Macs like yours";
  return info.step === 1 && groupShare(e) >= 1 - BLEND_SHOWN_BELOW
    ? "Your pay + Macs like yours"
    : info.tag;
}

/** "Step 3 of 4: Macs like yours, list price". */
export const stepTitle = (e: StepInput) => {
  const info = stepInfo(e);
  return `Step ${info.step} of 4: ${info.name}`;
};

/** One line per step for the detail: the one in use, the better ones it fell past (and why), the
 * ones below it. */
export function ladderLines(e: StepInput) {
  const at = stepOf(e);
  const share = groupShare(e);
  const few = fewMacs(e);
  return STEPS.map((s) => ({
    ...s,
    state:
      s.step === at
        ? ("using" as const)
        : s.step < at
          ? ("missing" as const)
          : ("below" as const),
    note:
      s.step === at
        ? s.step === 1 && share >= 1 - BLEND_SHOWN_BELOW
          ? `Using this, mixed with Macs like yours (${Math.round(share * 100)}%), weighted by how far each has missed on your Mac.`
          : few !== null
            ? `Using this. ${s.how} Only ${few === 1 ? "1 Mac" : "2 Macs"} like yours shared real pay on it lately, so it can swing more.`
            : `Using this. ${s.how}`
        : s.step < at
          ? s.missing
          : s.how,
  }));
}

/** The tag as one sentence, for screen readers and copied text. */
export const tagLabel = (e: StepInput) => {
  const info = stepInfo(e);
  return `Estimate from ${tagText(e)}: step ${info.step} of 4, ${info.rank.toLowerCase()}`;
};

/** Figures that are not "what this model pays now" and so carry no ladder step (Andrew Oct 29,
 * option A): a pay-at-a-load curve answers "what if load were here", and top speed is this Mac's
 * fastest measured output at list price (#165: not a cap). Each says so, and points at the one
 * "pays now" figure. */
export const OTHER_FIGURES = {
  curve: {
    tag: "Load curve",
    title: "Pay at a load, from past hours",
    how: "What this model paid at each load in past hours. It answers “what if load were here”, so it is not the estimate for now.",
  },
  speed: {
    tag: "Top speed",
    title: "Your Mac’s fastest measured speed",
    how: "Your Mac’s fastest measured output speed on this model, at today’s output price. Not a cap: real hours can pay more or less.",
  },
} as const;

export type OtherFigure = keyof typeof OTHER_FIGURES;

export const OTHER_FIGURES_FOOT =
  "The estimate for now is Pays now, tagged with its step (1 to 4).";
