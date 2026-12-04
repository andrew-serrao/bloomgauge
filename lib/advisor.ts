/**
 * The advisor (native/advice.py; Andrew Oct 30, "Build as shown"): the Manager's call in one
 * sentence with how likely it pays off, the evidence behind it, and yesterday's calls graded.
 * Mock: https://claude.ai/artifact/PWVVQGUsQAfX6ossUV68tN
 */
import type { StepInput } from './estimate-source';
import { centsText } from './model-pay';

export type AdviceRow = StepInput & {
  model: string;
  usdPerHour: number;
  low: number | null;
  high: number | null;
  serving: boolean;
};

export type Confidence = 'likely' | 'leaning' | 'tossup';

export type Advice = {
  kind: 'switch' | 'stay';
  model: AdviceRow;
  /** What the call is weighed against; null when nothing else may run here. */
  other: AdviceRow | null;
  /** Switch: the lead after the switch cost spread over 2 h. Stay: how far the closest falls short. */
  gainUsdPerHour: number | null;
  costUsd: number | null;
  chance: number | null;
  label: Confidence | null;
  /** 'track': this Mac's graded calls of the same kind; 'bands': the two estimates' ranges. */
  basis: 'track' | 'bands';
  n: number;
  /** Your pick holds the Mac: advice only. */
  held: boolean;
};

export type CallGrade =
  | { right: boolean; netUsd: number; pay: [number, number] }
  | { none: string };

export type Call = {
  at: number;
  kind: 'switch' | 'stay';
  model: string;
  other: string;
  chance: number;
  grade: CallGrade | null;
};

const rec = (v: unknown): v is Record<string, unknown> =>
  typeof v === 'object' && v !== null && !Array.isArray(v);
const fin = (v: unknown): v is number => typeof v === 'number' && Number.isFinite(v);
const numOr = (v: unknown) => (fin(v) ? v : null);

function readRow(v: unknown): AdviceRow | null {
  if (!rec(v) || typeof v.model !== 'string' || !fin(v.usdPerHour)) return null;
  const tier = v.tier === 'own' || v.tier === 'class' || v.tier === 'network' ? v.tier : null;
  if (!tier) return null;
  return {
    model: v.model,
    usdPerHour: v.usdPerHour,
    low: numOr(v.low),
    high: numOr(v.high),
    tier,
    paid: v.paid === true,
    ownWeight: numOr(v.ownWeight),
    ...(numOr(v.macs) != null ? { macs: numOr(v.macs) } : {}),
    serving: v.serving === true,
  };
}

export function readAdvice(v: unknown): Advice | null {
  if (!rec(v) || (v.kind !== 'switch' && v.kind !== 'stay')) return null;
  const model = readRow(v.model);
  if (!model) return null;
  const label =
    v.label === 'likely' || v.label === 'leaning' || v.label === 'tossup' ? v.label : null;
  return {
    kind: v.kind,
    model,
    other: readRow(v.other),
    gainUsdPerHour: numOr(v.gainUsdPerHour),
    costUsd: numOr(v.costUsd),
    chance: numOr(v.chance),
    label,
    basis: v.basis === 'track' ? 'track' : 'bands',
    n: fin(v.n) ? v.n : 0,
    held: v.held === true,
  };
}

export function readCalls(v: unknown): Call[] {
  const out: Call[] = [];
  for (const c of Array.isArray(v) ? v : []) {
    if (!rec(c) || !fin(c.at) || typeof c.model !== 'string' || typeof c.other !== 'string')
      continue;
    if (c.kind !== 'switch' && c.kind !== 'stay') continue;
    const g = c.grade;
    let grade: CallGrade | null = null;
    if (rec(g) && typeof g.none === 'string') grade = { none: g.none };
    else if (rec(g) && typeof g.right === 'boolean' && fin(g.netUsd)) {
      const pay = Array.isArray(g.pay) && g.pay.every(fin) ? (g.pay as [number, number]) : [0, 0];
      grade = { right: g.right, netUsd: g.netUsd, pay: pay as [number, number] };
    }
    out.push({ at: c.at, kind: c.kind, model: c.model, other: c.other, chance: fin(c.chance) ? c.chance : 0, grade });
  }
  return out;
}

export const CONFIDENCE_WORDS: Record<Confidence, string> = {
  likely: 'Likely',
  leaning: 'Leaning',
  tossup: 'Toss-up',
};

/** "7 in 10": the chance to the nearest tenth. */
export const inTen = (chance: number) => `${Math.round(chance * 10)} in 10`;

/** Filled dots of three: Likely 3, Leaning 2, Toss-up 1. */
export const dots = (label: Confidence | null) =>
  label === 'likely' ? 3 : label === 'leaning' ? 2 : label === 'tossup' ? 1 : 0;

const cents = (usd: number) => centsText(Math.abs(usd) * 100);
const signed = (usd: number) => `${usd < 0 ? '−' : '+'}${cents(usd)}`;

/** The sentence and its second line. */
export function adviceWords(a: Advice, label: (id: string) => string) {
  const name = label(a.model.model);
  if (a.kind === 'switch') {
    const gain = a.gainUsdPerHour != null ? `: about ${signed(a.gainUsdPerHour)}/h` : '';
    return {
      title: a.held ? `Recommended would run ${name}${gain}` : `Switch to ${name}${gain}`,
      sub: a.held
        ? 'Advice only. Your pick stays until you choose Recommended.'
        : 'After the switch cost. The Manager moves once it has led for 15 minutes.',
    };
  }
  if (!a.other)
    return { title: `Stay on ${name}`, sub: 'Nothing else can run on this Mac now.' };
  const other = label(a.other.model);
  const closest = a.other.usdPerHour - (a.model.usdPerHour ?? 0);
  const title = a.held ? `Your pick ${name} is still the best call` : `Stay on ${name}`;
  // Below 0.05¢/h the gap rounds to nothing.
  if (closest < 0.0005)
    return {
      title,
      sub:
        closest > -0.0005
          ? `Nothing else pays more. Closest: ${other}, about the same.`
          : `Nothing else pays more. Closest: ${other}, ${cents(closest)}/h less.`,
    };
  return {
    title,
    sub:
      `Nothing pays enough more to switch. Closest: ${other}, ${cents(closest)}/h more` +
      (a.costUsd ? `, but switching costs ${cents(a.costUsd)}.` : '.'),
  };
}

/** What "N in 10" stands on. */
export function chanceBasis(a: Advice) {
  if (a.chance == null) return '';
  if (a.basis === 'track')
    return `Of ${a.n} past calls like this on this Mac, about ${inTen(a.chance)} paid off.`;
  return (
    `From how much the two ranges overlap: ${inTen(a.chance)}. ` +
    (a.n
      ? `${a.n} past call${a.n === 1 ? '' : 's'} like this so far; from 20 the real record takes over.`
      : 'No past calls like this yet; from 20 the real record takes over.')
  );
}

/** Local midnight before `now` (seconds), and the one before it. */
function dayStarts(now: number) {
  const d = new Date(now * 1000);
  d.setHours(0, 0, 0, 0);
  const today = d.getTime() / 1000;
  d.setDate(d.getDate() - 1);
  return { today, yesterday: d.getTime() / 1000 };
}

/** Yesterday's calls (local day): how many were graded, right, and the net in USD. */
export function yesterday(calls: Call[], now: number) {
  const { today, yesterday: start } = dayStarts(now);
  const day = calls.filter((c) => c.at >= start && c.at < today);
  let right = 0;
  let graded = 0;
  let net = 0;
  let none = 0;
  let waiting = 0;
  for (const c of day) {
    if (!c.grade) waiting++;
    else if ('none' in c.grade) none++;
    else {
      graded++;
      if (c.grade.right) right++;
      net += c.grade.netUsd;
    }
  }
  return { calls: day, graded, right, net, none, waiting };
}

/** "Yesterday's calls: 2 of 3 right, net +1.8¢", or null without a graded call yesterday
 * ("none graded yet" said nothing, Oct 30). */
export function yesterdayTitle(s: ReturnType<typeof yesterday>) {
  if (!s.graded) return null;
  return `Yesterday's calls: ${s.right} of ${s.graded} right, net ${signed(s.net)}`;
}

/** One graded call in words. */
export function callLine(c: Call, label: (id: string) => string) {
  const call = c.kind === 'switch' ? `Switch to ${label(c.model)}` : `Stay on ${label(c.model)}`;
  if (!c.grade) return { call, result: 'Grading after 2 h', what: '', tone: 'quiet' as const };
  if ('none' in c.grade)
    return { call, result: "Can't grade", what: `No Macs like yours ran ${label(c.grade.none)} then.`, tone: 'quiet' as const };
  const [mine, theirs] = c.grade.pay;
  return {
    call,
    result: `${c.grade.right ? 'Right' : 'Wrong'} · ${signed(c.grade.netUsd)}`,
    what: `${label(c.model)} paid ${cents(mine)}/h, ${label(c.other)} ${cents(theirs)}/h over the 2 h.`,
    tone: c.grade.right ? ('good' as const) : ('bad' as const),
  };
}
