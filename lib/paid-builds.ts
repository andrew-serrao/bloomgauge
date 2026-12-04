// A $0 build in the Manager's model list whose paid build is missing (Nov 20, a tester's M4 Max
// 64 GB): their list had Gemma 4 26B (gemma-4-26b, $0 network-wide for 7 days, which Recommended
// never picks since #246) but not Gemma 4 26B QAT 4-bit, the build all paid Gemma work goes to,
// so the Manager could never choose Gemma. The backend names each such pair
// (native/unpaid_builds.py paid_swaps, `paidBuilds` on /api/optimizer); this file only reads and
// words it. Display only: nothing here changes what the Manager does.
import { distinctLabels } from './model-label';

export type PaidBuild = {
  /** The $0 build in the list. */
  model: string;
  /** The paid build to turn on. */
  paid: string;
};

export type ManagerList = {
  /** The Manager is on (mode 'demand'). */
  on: boolean;
  /** The saved "Models the Manager uses"; empty when none is saved (the tag is then not shown). */
  selected: string[];
  paidBuilds: PaidBuild[];
};

const id = (v: unknown): v is string =>
  typeof v === 'string' && v.length > 0 && v.length <= 200;

/** `paidBuilds` from an /api/optimizer reply (full or view=run); [] for anything unreadable or
 * from an app without it. */
export function readPaidBuilds(value: unknown): PaidBuild[] {
  if (!Array.isArray(value)) return [];
  return value
    .filter(
      (r): r is PaidBuild =>
        !!r &&
        typeof r === 'object' &&
        id(r.model) &&
        id(r.paid) &&
        r.model !== r.paid,
    )
    .slice(0, 8)
    .map((r) => ({ model: r.model, paid: r.paid }));
}

/** The Manager list facts from an /api/optimizer reply, or null when it has no mode. */
export function readManagerList(value: unknown): ManagerList | null {
  if (!value || typeof value !== 'object') return null;
  const v = value as Record<string, unknown>;
  if (typeof v.mode !== 'string') return null;
  return {
    on: v.mode === 'demand',
    selected: Array.isArray(v.selected) ? v.selected.filter(id) : [],
    paidBuilds: readPaidBuilds(v.paidBuilds),
  };
}

/** A "Pays now, by model" row the Manager can't choose: the Manager is on, a list is saved, and
 * the model is not in it. */
export function notInManagerList(
  list: ManagerList | null | undefined,
  model: string,
): boolean {
  return (
    !!list &&
    list.on &&
    list.selected.length > 0 &&
    !model.startsWith('@combo:') &&
    !list.selected.includes(model)
  );
}

export const NOT_IN_LIST = 'not in your Manager list';
export const NOT_IN_LIST_TITLE =
  'The Manager uses only the models in its list, so it won’t choose this one. To add it: Control, Models the Manager uses, Edit.';

/** The notice's words for one pair; `label` names a model (the two builds are told apart). */
export function paidBuildText(
  swap: PaidBuild,
  label: (id: string) => string,
): { title: string; text: string } {
  const name = distinctLabels([swap.model, swap.paid], label);
  const paid = name(swap.paid);
  return {
    title: `Turn on ${paid} for the Manager`,
    text: `Your Manager list has ${name(swap.model)}, a build Darkbloom paid nothing for this week, but not ${paid}, the build that pays. The Manager can only choose models in its list. To add it: Control, Models the Manager uses, Edit, then tap ${paid}.`,
  };
}
