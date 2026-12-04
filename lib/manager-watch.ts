// "Weighing a switch" (1.62, Andrew Oct 20): while Standard watches a model that pays more than
// home, the Manager says so, with when it started watching and how long is left. The numbers come
// from the Manager itself (native/switch_rules.py watch_view), the same 5-minute windows the rule
// counts, so the card cannot disagree with the switch.
import { approx } from './approx';
import type { StepInput } from './estimate-source';
import {
  clock,
  rate,
  type CandidateState,
  type ManagerFollowing,
  type ManagerRecommended,
  type ManagerWatch,
  type SkipReason,
} from './optimizer-manager';

/** The final check after the hold ("+5 min final check", switch_rules.py). */
export const FINAL_CHECK_SECONDS = 300;
/** The Standard hold, before the final check: 15 + 5 = 20 in all (switch_rules.py STANDARD_HOLD). */
export const BASE_HOLD_MINUTES = 15;
/** A lead this many times the bar needs only the short hold (switch_rules.py FAST_SHARE). */
export const FAST_SHARE = 2;
/** A 5-minute window up to this share under the bar still counts (switch_rules.py GRACE_SHARE). */
export const GRACE_PERCENT = 10;

export type WatchTone = 'watching' | 'warn' | 'quiet';
export type WatchCard = {
  tone: WatchTone;
  pill: string;
  title: string;
  /** Seconds to the switch (the hold's end plus the final check); null when no clock runs. */
  left: number | null;
  /** 0 to 1 along the hold and the final check; null when no clock runs. */
  progress: number | null;
  /** "Started watching 2:22 PM" / "Switches about 2:47 PM". */
  started: string | null;
  switches: string | null;
  /** The lead over home and the bar it must beat, in ¢/h; null without a reading. */
  lead: string | null;
  bar: string | null;
  /** What the bar is made of, in ¢/h, in the order they add up; null without a reading. */
  parts: { label: string; value: string }[] | null;
  note: string | null;
  /** The detail behind the note's ⓘ; null when the note says it all. */
  noteTip: string | null;
};

/** "4:05", "0:09", "1:02:09": a clock to count down on. */
export function leftText(seconds: number): string {
  const s = Math.max(0, Math.floor(seconds));
  const h = Math.floor(s / 3600),
    m = Math.floor((s % 3600) / 60),
    r = s % 60;
  const two = (n: number) => String(n).padStart(2, '0');
  return h ? `${h}:${two(m)}:${two(r)}` : `${m}:${two(r)}`;
}

const signedRate = (n: number | null) =>
  n == null ? null : `${n >= 0 ? '+' : ''}${rate(n)}`;

/** The bar's three parts as the card lists them (switch_rules.py pay_signal): the same numbers
 * that add up to `need`, so "Needed" is never a figure the reader has to take on trust. */
function needParts(
  p: ManagerWatch['needParts'],
  home: string,
  share: number | null,
  basis: ManagerWatch['marginBasis'],
): WatchCard['parts'] {
  if (!p) return null;
  const pct = share == null ? '' : `${Math.round(share * 100)}% of `;
  const measured = basis === 'measured' ? ', measured on this Mac' : '';
  return [
    { label: 'Cost of switching, over 2 h', value: rate(p.cost) },
    { label: 'Minimum gain worth a switch', value: rate(p.floor) },
    {
      label: `Margin for estimate error (${pct || 'a share of '}${home}’s pay${measured})`,
      value: rate(p.margin),
    },
  ];
}

/** What the card says for one watch. `home` and `label` are the display names. */
export function watchCard(
  w: ManagerWatch,
  home: string | null,
  now: number,
  label: (id: string) => string,
): WatchCard {
  const against = home ? label(home) : 'home';
  if (w.state === 'away')
    return {
      tone: 'quiet',
      pill: 'Not weighing a switch',
      title: `${against} is not serving right now`,
      left: null,
      progress: null,
      started: null,
      switches: null,
      lead: null,
      bar: null,
      parts: null,
      note: `It weighs a switch while ${against}, the model it runs, is serving.`,
      noteTip: null,
    };
  if (w.state === 'idle' || w.model == null)
    return {
      tone: 'quiet',
      pill: 'Not weighing a switch',
      title: `No model pays more than ${against} right now`,
      left: null,
      progress: null,
      started: null,
      switches: null,
      lead: null,
      bar: null,
      parts: null,
      note: 'It starts weighing a switch when another model pays more than the model it runs by the margin it needs.',
      noteTip: null,
    };
  const model = label(w.model);
  const card = (c: Partial<WatchCard> & Pick<WatchCard, 'pill' | 'title'>) => ({
    tone: 'quiet' as WatchTone,
    left: null,
    progress: null,
    started: null,
    switches: null,
    lead: signedRate(w.gain),
    bar: w.need == null ? null : rate(w.need),
    parts: needParts(w.needParts, against, w.marginShare, w.marginBasis),
    note: null,
    noteTip: null,
    ...c,
  });
  const ends = w.armsAt != null ? w.armsAt + FINAL_CHECK_SECONDS : null;
  const clockFacts =
    w.since != null && ends != null
      ? {
          left: Math.max(0, ends - now),
          progress: Math.min(
            1,
            Math.max(0, (now - w.since) / (ends - w.since)),
          ),
          started: `Started watching ${clock(w.since)}`,
          switches: `Switches about ${clock(ends)}`,
        }
      : {};
  switch (w.state) {
    case 'watching':
      return card({
        tone: 'watching',
        pill: 'Weighing a switch',
        title: `Watching ${model} against ${against}`,
        ...clockFacts,
        note: w.fast
          ? 'Far ahead, so a short hold.'
          : `${model} has to stay at least ${rate(w.need)} ahead of ${against} for ${w.holdMinutes ?? BASE_HOLD_MINUTES} min (up to ${GRACE_PERCENT}% under still counts), then a 5 min final check.`,
        noteTip: w.fast
          ? `At least ${FAST_SHARE}× the ${rate(w.need)} it needs, so ${w.holdMinutes ?? 5} min ahead and a 5 min final check, instead of ${BASE_HOLD_MINUTES} + 5.`
          : null,
      });
    case 'final':
      return card({
        tone: 'watching',
        pill: 'Final check',
        title: `${model} held for ${w.holdMinutes ?? BASE_HOLD_MINUTES} min`,
        ...clockFacts,
        note: w.fast
          ? 'Far ahead, so a short hold.'
          : 'Checking the last 5 min before it switches.',
        noteTip: w.fast
          ? `At least ${FAST_SHARE}× the ${rate(w.need)} it needs, so ${w.holdMinutes ?? 5} min ahead and a 5 min final check, instead of ${BASE_HOLD_MINUTES} + 5.`
          : null,
      });
    case 'held':
      return card({
        tone: 'warn',
        pill: 'Held back',
        title: `${model} is ahead, but ${w.whyText ?? 'something is in the way'}`,
        started: clockFacts.started ?? null,
        note: w.until != null ? `Waits until ${clock(w.until)}.` : null,
      });
    case 'under':
      return card({
        tone: 'quiet', // an ordinary wait, nothing is wrong
        pill: 'Ahead, but not enough',
        title: `${model} pays more than ${against}, but not enough`,
        note: w.reset
          ? `It fell under the bar at ${clock(w.reset.at)} after ${w.reset.heldMinutes} min. The clock starts again when the lead gets within ${GRACE_PERCENT}% of the bar.`
          : `The clock starts when the lead gets within ${GRACE_PERCENT}% of the bar.`,
      });
    case 'reset':
      return card({
        tone: 'quiet', // it fell back under the bar: the usual way a watch ends
        pill: 'Clock reset',
        title: `${model} fell back under the bar${w.reset ? ` at ${clock(w.reset.at)}` : ''}`,
        lead: null,
        bar: null,
        parts: null,
        note: w.reset
          ? `It had held ${w.reset.heldMinutes} min. Watching starts again when its lead gets within ${GRACE_PERCENT}% of the bar.`
          : null,
      });
  }
}

export type CandidateLine = {
  model: string;
  name: string;
  /** What it pays now, ¢/h. */
  pay: string;
  /** Its lead over home and the bar it must beat, ¢/h: "+1.2¢/h of 2.8¢/h needed". */
  lead: string;
  state: CandidateState;
  /** "Ahead of the bar", "Watching 2 of 3", "Final check", "Held back", "Under the bar", "Behind". */
  status: string;
  tone: WatchTone;
};

/** The models the Manager weighs at once, one line each, with home's own pay for the heading
 * (null without a candidate). The same numbers as the watch above them (switch_rules.py). */
export function candidateLines(
  w: ManagerWatch,
  label: (id: string) => string,
): { homePay: string; lines: CandidateLine[] } | null {
  const list = w.candidates ?? [];
  if (!list.length) return null;
  const status = (c: (typeof list)[number]): [string, WatchTone] => {
    switch (c.state) {
      case 'final':
        return ['Final check', 'watching'];
      case 'watching':
        return [
          c.needed ? `Watching ${c.passing} of ${c.needed}` : 'Watching',
          'watching',
        ];
      case 'held':
        return ['Held back', 'warn'];
      case 'under':
        return ['Under the bar', 'quiet'];
      default:
        return ['Pays less', 'quiet'];
    }
  };
  return {
    homePay: rate(list[0].homeUsdPerHour),
    lines: list.map((c) => {
      const [text, tone] = status(c);
      return {
        model: c.model,
        name: label(c.model),
        pay: rate(c.usdPerHour),
        lead: `${signedRate(c.gain)} · needs ${rate(c.need)}`,
        state: c.state,
        status: text,
        tone,
      };
    }),
  };
}

export type WeighedLine = {
  model: string;
  name: string;
  pay: string;
  /** "Your recent pay, 4.6–41¢/h". */
  basis: string;
  /** "4.6–41¢/h" ('' without a range) and the ladder step behind it, for the source tag in
   * place of `basis` (lib/estimate-source.ts); null from an older backend. */
  range: string;
  step: StepInput | null;
  /** Its pay as a share of the best-paid model's, 0 to 1: the row's bar. */
  share: number;
  status: string;
  tone: WatchTone;
};

/** Why a model paying more is not weighed, in a few plain words (Andrew, Oct 30: Qwen 3.5 35B
 * A3B showed 15¢/h on the graph and wasn't in the list). */
export const SKIP_TEXT: Record<SkipReason, string> = {
  rough: 'Rough estimate only, never a reason to switch',
  wave: 'in a pay wave',
  held: 'held back after a failed load',
  download: 'not downloaded',
};

export type SkippedLine = {
  model: string;
  name: string;
  pay: string;
  step: StepInput | null;
  why: string;
};

/** The models paying more that the list leaves out, best first, each with why. */
export function skippedLines(
  rec: ManagerRecommended | null | undefined,
  label: (id: string) => string,
): SkippedLine[] {
  return (rec?.skipped ?? []).map((s) => ({
    model: s.model,
    name: label(s.model),
    pay: `${approx(rate(s.usdPerHour))}`,
    step: s.step ?? null,
    why: SKIP_TEXT[s.why],
  }));
}

/** "Models weighed" (Andrew Oct 27: the list went away when the Manager runs Recommended): every
 * model Recommended weighs, best first after the cost of switching (native/recommend.py `ranked`),
 * with the one it moves to next. The one on the Mac is not a row: the Running line above names it,
 * and the list is what it is weighed against (Andrew, Oct 29). Null with nothing to list. */
export function weighedLines(
  rec: ManagerRecommended | null | undefined,
  following: ManagerFollowing | null | undefined,
  label: (id: string) => string,
): { serving: string | null; lines: WeighedLine[] } | null {
  const list = rec?.ranked ?? [];
  if (!list.length) return null;
  const serving = list.find((r) => r.serving) ?? null;
  const lead = following?.lead ?? null;
  const top = Math.max(...list.map((r) => r.usdPerHour ?? 0));
  const status = (r: (typeof list)[number]): [string, WatchTone] => {
    if (lead && lead.model === r.model)
      return lead.waiting
        ? ['Leads, waiting', 'warn']
        : [`Moves ${clock(lead.until)}`, 'watching'];
    if (rec && r.model === rec.model) return ['Recommended', 'quiet'];
    if (
      serving?.usdPerHour != null &&
      (r.usdPerHour ?? 0) <= serving.usdPerHour
    )
      return ['Pays less', 'quiet'];
    return serving ? ['Not enough ahead', 'quiet'] : ['', 'quiet'];
  };
  return {
    serving: serving ? label(serving.model) : null,
    lines: list.filter((r) => r !== serving).map((r) => {
      const [text, tone] = status(r);
      const range =
        r.low != null && r.high != null
          ? `, ${rate(r.low).replace(/¢\/h$/, '')}–${rate(r.high)}`
          : '';
      return {
        model: r.model,
        name: label(r.model),
        pay: `${approx(rate(r.usdPerHour))}`,
        basis: `${r.label ?? 'Estimate'}${range}`,
        range: range.replace(/^, /, ''),
        step: r.step ?? null,
        share: top > 0 ? Math.max(0, (r.usdPerHour ?? 0) / top) : 0,
        status: text,
        tone,
      };
    }),
  };
}
