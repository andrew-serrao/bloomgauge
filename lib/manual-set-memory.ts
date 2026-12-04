// Memory for Manual's model checklist (components/dashboard/manual-models-menu.tsx, beta 59).
// It reads BloomGauge's own load budget per model (native/optimizer.py memory_budget: weights +
// reserve + activation + 1 GB, against what's free after unloading), not the catalog sizes:
// on Oct 13 the catalog sum (21.3 + 6.8 GB) undersold Nemotron, which needs 32.6 GB alone, and
// Darkbloom refused it. A set adds up as native/model_combinations.py pair_budget does: every
// model's weights, one reserve, the largest activation, 1 GB per model. Never a block (Andrew:
// allow, but warn).

export type SetMemoryModel = {
  id: string;
  name: string;
  memoryGB?: number | null;
  loadBudget?: {
    afterUnloadGB: number;
    requiredGB: number;
    reserveGB?: number;
  } | null;
};

const finite = (v: unknown): v is number =>
  typeof v === 'number' && Number.isFinite(v);

/** Darkbloom's activation reserve for a model (memory_budget / pair_budget). */
export const activationGB = (model: string) =>
  model === 'gpt-oss-20b' ? 3.5 : 5.5;

export type SetMemory = {
  /** GB the chosen set needs (load budget), else the catalog sizes' sum; 0 with none chosen. */
  requiredGB: number;
  /** GB free after unloading; null when unknown. */
  freeGB: number | null;
  /** From the load budget (true) or catalog sizes only (false: no warning then). */
  budgeted: boolean;
  /** The set needs more than is free. */
  short: boolean;
  /** Chosen models that can't load on this Mac even alone. */
  tooBig: { name: string; requiredGB: number; freeGB: number }[];
};

export function setMemory(
  models: readonly SetMemoryModel[],
  chosen: readonly string[],
): SetMemory {
  const picked = models.filter((m) => chosen.includes(m.id));
  const budgets = models
    .map((m) => m.loadBudget)
    .filter(
      (b): b is NonNullable<SetMemoryModel['loadBudget']> =>
        !!b && finite(b.afterUnloadGB) && finite(b.requiredGB),
    );
  const freeGB = budgets.length
    ? Math.max(...budgets.map((b) => b.afterUnloadGB))
    : null;
  const withBudget = picked.filter(
    (m) =>
      m.loadBudget &&
      finite(m.loadBudget.afterUnloadGB) &&
      finite(m.loadBudget.requiredGB),
  );
  const budgeted =
    picked.length > 0 && withBudget.length === picked.length && freeGB != null;
  if (!budgeted)
    return {
      requiredGB: picked.reduce((sum, m) => sum + (m.memoryGB ?? 0), 0),
      freeGB,
      budgeted: false,
      short: false,
      tooBig: [],
    };
  const reserve = Math.max(
    0,
    ...withBudget.map((m) => m.loadBudget!.reserveGB ?? 0),
  );
  // One model: its own budget. Several: weights each, one reserve, the largest activation.
  const requiredGB =
    picked.length === 1
      ? picked[0].loadBudget!.requiredGB
      : picked.reduce(
          (sum, m) =>
            sum +
            Math.max(
              0,
              m.loadBudget!.requiredGB - reserve - activationGB(m.id) - 1,
            ) +
            1,
          reserve + Math.max(...picked.map((m) => activationGB(m.id))),
        );
  const tooBig = picked
    .filter((m) => m.loadBudget!.requiredGB > m.loadBudget!.afterUnloadGB)
    .map((m) => ({
      name: m.name,
      requiredGB: m.loadBudget!.requiredGB,
      freeGB: m.loadBudget!.afterUnloadGB,
    }));
  return {
    requiredGB,
    freeGB,
    budgeted: true,
    short: requiredGB > freeGB!,
    tooBig,
  };
}

const gb = (v: number) => `${(Math.round(v * 10) / 10).toFixed(1)} GB`;

/** The status line under the checklist: "2 chosen · needs 38.9 GB · 31.5 GB free". */
export function setMemoryLine(n: number, m: SetMemory): string {
  if (!n) return '0 chosen';
  if (!m.budgeted)
    return `${n} chosen${m.requiredGB > 0 ? ` · ${Math.round(m.requiredGB)} GB` : ''}`;
  return `${n} chosen · needs ${gb(m.requiredGB)} · ${gb(m.freeGB!)} free`;
}

/** The warnings, one line each: a model that can never load here by name, else the set. */
export function setMemoryWarnings(m: SetMemory): string[] {
  if (m.tooBig.length)
    return m.tooBig.map(
      (t) =>
        `${t.name} won’t load on this Mac: needs ${gb(t.requiredGB)}, ${gb(t.freeGB)} free.`,
    );
  return m.short
    ? [
        `Not enough memory for all of these: they need ${gb(m.requiredGB)}, ${gb(m.freeGB!)} free. Darkbloom may not load them all.`,
      ]
    : [];
}
