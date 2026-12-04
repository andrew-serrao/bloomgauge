// One name per number, one word per state (Andrew approved Oct 6; the full table is the
// GLOSSARY in work/onboarding-2026-09-30/TRIM-UI.md). Every screen, the phone view and My Macs
// use these words; a number never has two names and a name never means two numbers.
//
//   Today        confirmed earnings since local midnight          (not "today so far")
//   Now ¢/h      earning rate over the last 30 min, everywhere, two decimals ("6.10¢/h", the
//                Pulse's paceCents, the menu bar's cents_per_hour)  (not "pace", "rate"); the
//                Pulse can show 1 min / 5 min / 1 h instead, labelled "per hour · 5 min" and
//                never called Now (lib/earnings-pulse.ts pulseWindowTag)
//   This hour    confirmed this clock hour, "→ ≈$X" at its end     (not "hour end")
//   End of day   "≈$X by end of day" + Good/Great day              (not "outlook", "forecast")
//   Balance      what can be withdrawn; Lifetime: all earnings ever
//   Load         requests per warm Mac for a model, now            (not "demand", "busy")
//   ×usual       load ÷ usual load at this hour, always a number   (not "busy", "quiet"); usual is
//                the model's last 7 days at this hour, from the network's hourly counters until
//                this Mac has recorded a week of its own (lib/model-load.ts)
//   Pay zone     Quiet / Fair / Good / Great on this Mac's own scale (7-day hourly p50 / p75 /
//                p90, all models; until 24 warm hours, what Gemma usually pays on this Mac, else
//                on Macs like it, at 0.5 / 1 / 2×), only ever about pay and never × home: Model
//                demand places a model's expected pay at its load on it, Manager's rule colours
//                each model's Load bar with it (both lib/pay-zones.ts viewYardstick), the Pulse
//                what it earns now (lib/pulse-ruler.ts), which adds On fire above the top hour (p99)
//   ×normal      Now ¢/h ÷ this Mac's normal at this clock hour, all days ("2.3× normal for 5 PM")
//   vs home      a model's expected ¢/h ÷ the home model's ("1.8×")
//   Tokens/hour  output tokens per hour served by this Mac          (not tokens/min, tokens/s)
//   Price        Darkbloom's public price per M tokens, in / out    (not "spot price")
//   Ready        share of awake, not-stopped time that was paid     (not "uptime", "health")

/** A Mac's (or this Mac's) state, one word everywhere; a reason may follow after " · ". */
export const MAC_STATES = [
  'Serving', // model loaded, paid jobs in the last 10 min
  'Idle', // model loaded, no paid jobs for 10+ min
  'Loading', // model loading or warming
  'Switching', // changing models
  'Stopped', // Darkbloom not running: "· by you", "· by BloomGauge", "· update"
  'Offline', // Mac not reporting, with its age: "Offline 2h"
  "Can't reach", // My Macs can't reach that Mac's dashboard
  'Not earning', // running, but paid work isn't reaching it: "· not routed"
] as const;
export type MacState = (typeof MAC_STATES)[number];

/** States that sort first and draw in amber/red. */
export const PROBLEM_STATES: readonly MacState[] = [
  'Stopped',
  'Offline',
  "Can't reach",
  'Not earning',
];

/** The one Idle test (Andrew, Oct 6), for My Macs, the Models screens and the phone Glance
 * alike: a Mac whose model is loaded and ready ("warm") is Idle when its Now ¢/h (the 30-minute
 * rate, the snapshot pulse's steady window) is 0, else Serving. With no rate reading it stays
 * Serving: loaded and ready, and nothing says it went quiet. null when not warm (the caller
 * says Loading, Switching, Stopped…). Any unit: only zero against more than zero matters.
 * `recentPaidJobs` (beta 56, native/machines.py): that Mac's paid jobs in the last 10 min, the
 * glossary's own test; when a Mac sends it, it decides (none: Idle, any: Serving). */
export function macStateFromPace(
  warm: boolean,
  ratePerHour: number | null | undefined,
  recentPaidJobs?: number | null,
): 'Serving' | 'Idle' | null {
  if (!warm) return null;
  if (recentPaidJobs != null && Number.isFinite(recentPaidJobs))
    return recentPaidJobs > 0 ? 'Serving' : 'Idle';
  return ratePerHour != null && Number.isFinite(ratePerHour) && ratePerHour <= 0
    ? 'Idle'
    : 'Serving';
}

/** "Serving" or "Stopped · by you": the word, then one or two reason words. */
export function stateLine(state: MacState, reason?: string | null): string {
  const why = reason?.trim();
  return why ? `${stateWord(state)} · ${why}` : stateWord(state);
}

/** The word a Mac in the quiet state reads as everywhere (Andrew, Oct 21: "use Waiting for paid
 * jobs everywhere"). The state key stays 'Idle' (it is what Macs send each other); only the
 * words people read change. */
export const IDLE_WORD = 'Waiting for paid jobs';
export const stateWord = (state: string): string =>
  state === 'Idle' ? IDLE_WORD : state;

/** Who holds a Mac's Darkbloom on purpose (native/guardian_pause.py): BloomGauge's Pause on
 * battery, your Pause now, or a Darkbloom add-on. */
export const PAUSE_BYS = ['battery', 'user', 'addon'] as const;
export type PauseBy = (typeof PAUSE_BYS)[number];
/** The pause a summary, a verdict or a report names, else null. */
export const pauseOf = (value: unknown): PauseBy | null =>
  PAUSE_BYS.find((by) => by === value) ?? null;

/** The word a Mac held on purpose reads as (Andrew, Oct 27: "paused for power", not Stopped, not
 * amber). Like Idle's words, only what people read changes: to the other Macs and the website that
 * Mac is still Stopped · by you (MAC_STATES, the summary's `reason`), and a build that knows the
 * summary's `pause` says Paused. It is no problem state: nothing is wrong, the Mac serves again by
 * itself. */
export const PAUSED_WORD = 'Paused';
/** What follows "Paused": why Darkbloom is held. */
export const PAUSE_AFTER: Readonly<Record<PauseBy, string>> = {
  battery: 'for power',
  user: 'by you',
  addon: 'by an add-on',
};
/** "Paused for power", "Paused by you", "Paused by an add-on". */
export const pauseLine = (by: PauseBy): string =>
  `${PAUSED_WORD} ${PAUSE_AFTER[by]}`;
/** When a paused Mac serves again, for a sentence about it: "Studio serves again when plugged in". */
export const PAUSE_NEXT: Readonly<Record<PauseBy, string>> = {
  battery: 'serves again when plugged in',
  user: 'serves again when you resume',
  addon: 'serves again when the add-on lets go',
};

/** A ratio as the glossary writes it: one decimal, "<0.1×" below a tenth, "—" unknown. */
export function ratioText(ratio: number | null | undefined): string {
  if (ratio == null || !Number.isFinite(ratio) || ratio < 0) return '—';
  if (ratio > 0 && ratio < 0.1) return '<0.1×';
  return `${(Math.round(ratio * 10) / 10).toFixed(1)}×`;
}

/** Load against usual at this hour: "2.1× usual" (always a number, never "busy"/"quiet"). Above
 * 10 it reads "over 10× usual", as ×normal does (lib/pulse-ruler.ts): a model that is nearly idle
 * at this hour has a usual near 0, and 0.32 over 0.022 read "14.3× usual" (Qwen 3.5 35B A3B, Oct
 * 23); the figure is a ratio of two tiny loads, not a precise 14.3. */
export function timesUsual(ratio: number | null | undefined): string {
  const text = ratioText(ratio);
  if (text === '—') return '—';
  return ratio != null && ratio > 10 ? 'over 10× usual' : `${text} usual`;
}

/** A model's expected pay against the model the Manager runs: "1.8× what runs", or "1.8× what
 * Studio runs" when a fleet is shown and the comparison is one Mac's. */
export function vsHome(
  ratio: number | null | undefined,
  macName?: string | null,
): string {
  const text = ratioText(ratio);
  if (text === '—') return '—';
  return macName ? `${text} what ${macName} runs` : `${text} what runs`;
}

/** The backend's "Statistics paused · …" in the glossary's words (spec §6): "Counting paused · …".
 * native/ still writes the old form, which saved readings and tests match on. */
export function countingText(detail: string): string {
  return detail.replace(/^(\s*)statistics paused/i, '$1Counting paused');
}
