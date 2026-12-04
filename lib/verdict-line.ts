/**
 * The Overview's verdict line (Andrew, Oct 30): one answer to "is my Mac on the right model?".
 * Manual and Your pick get a card that asks them to act, since nothing moves for them; while the
 * Manager runs Recommended it acts on its own, so the line only says what it is doing.
 * Autopilot hides it (Darkbloom picks the models). The card reads only the advisor's call
 * (recommended.advice): it already skips models the Manager holds back after a failed load, and
 * the Control page shows the same call, so the two can't disagree.
 */
import {
  clock,
  followsRecommended,
  rate,
  type ManagerView,
  type RankedModel,
} from './optimizer-manager';
import type { Advice, AdviceRow } from './advisor';
import type { StepInput } from './estimate-source';

export type VerdictFigure = {
  model: string;
  name: string;
  pay: string;
  step: StepInput | null;
  /** The ladder step's name when the backend sends no step ("Your recent pay"…). */
  label: string | null;
};

export type Verdict =
  | {
      /** The Manager runs Recommended: one quiet line. */
      mode: 'recommended';
      kind: 'stay' | 'switch' | 'waiting';
      text: string;
      figure: VerdictFigure | null;
    }
  | {
      /** Manual or Your pick: a card, since nothing moves unless they act. */
      mode: 'manual' | 'pick';
      kind: 'stay' | 'switch';
      title: string;
      model: string;
      gain: string | null;
      best: VerdictFigure;
      serving: VerdictFigure | null;
      action: string | null;
      advice: Advice;
    };

function figure(r: RankedModel, label: (id: string) => string): VerdictFigure {
  return {
    model: r.model,
    name: label(r.model),
    pay: rate(r.usdPerHour),
    step: r.step ?? null,
    label: r.label,
  };
}

/** Null when there is nothing to say: no recommendation yet, nothing serving, or Autopilot. */
export function verdictLine(
  view: ManagerView | null,
  label: (id: string) => string,
  autopilot = false,
): Verdict | null {
  const rec = view?.recommended;
  if (!view || !rec || autopilot) return null;
  const ranked = rec.ranked;
  const serving = ranked.find((r) => r.serving) ?? null;
  const row = (model: string) => ranked.find((r) => r.model === model) ?? null;
  if (view.active && followsRecommended(view)) {
    const lead = view.following?.lead ?? null;
    const running = serving ?? (view.home ? row(view.home.model) : null);
    if (lead) {
      const to = row(lead.model);
      const name = label(lead.model);
      // The advisor's lead after the switch cost when its call is this move, as Control says it;
      // the bare gap only when it has none.
      const a = rec.advice;
      const ahead =
        a?.kind === 'switch' && a.model.model === lead.model
          ? a.gainUsdPerHour
          : to?.usdPerHour != null && running?.usdPerHour != null
            ? to.usdPerHour - running.usdPerHour
            : null;
      const gain = ahead != null ? ` · +${rate(ahead)}` : '';
      return {
        mode: 'recommended',
        kind: lead.waiting ? 'waiting' : 'switch',
        text: lead.waiting
          ? `${name} leads, waiting (${lead.waiting === 'limit' ? 'moved twice this hour' : 'left it under 30 min ago'})`
          : `switching to ${name} at ${clock(lead.until)}${gain}`,
        figure: to ? figure(to, label) : null,
      };
    }
    if (!running) return null;
    return {
      mode: 'recommended',
      kind: 'stay',
      text: `staying on ${label(running.model)} · ${rate(running.usdPerHour)}`,
      figure: figure(running, label),
    };
  }
  const a = rec.advice;
  if (!a || !serving) return null;
  const mode = view.active ? 'pick' : 'manual';
  const call = adviceFigure(a.model, label);
  if (a.kind === 'stay')
    return {
      mode,
      kind: 'stay',
      title: 'Stay on',
      model: call.name,
      gain: null,
      best: call,
      serving: null,
      action: null,
      advice: a,
    };
  return {
    mode,
    kind: 'switch',
    title: mode === 'pick' ? 'Recommended would run' : 'Switch to',
    model: call.name,
    // The advisor's lead after the switch cost spread over 2 h, as the Control page says it.
    gain: a.gainUsdPerHour != null ? `+${rate(a.gainUsdPerHour)}` : null,
    best: call,
    serving: a.other ? adviceFigure(a.other, label) : null,
    action: mode === 'pick' ? 'Use Recommended' : 'Switch now',
    advice: a,
  };
}

function adviceFigure(r: AdviceRow, label: (id: string) => string): VerdictFigure {
  return {
    model: r.model,
    name: label(r.model),
    pay: rate(r.usdPerHour),
    step: r,
    label: null,
  };
}
