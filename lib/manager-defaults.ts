// Control › Manager's rule › Manager (beta 58; Andrew, Oct 8: "a default that matches my current
// rules"): the Manager's default switch rules, one row per model. The rules come from the engine
// (native/switch_rules.py MANAGER_DEFAULTS, GET /api/switch-rules `defaults`; switchAt /
// backBelow in Load: requests per warm Mac). A model without one is off. "Custom rules" is the
// per-model editor (switch-rules.tsx).
import { pressureText } from './pay-zones';
import type { Rules } from './switch-rules';
export type DefaultRow = {
  id: string;
  kind: 'home' | 'rule' | 'off';
  switchAt: number | null;
  backBelow: number | null;
  now: number | null;
  /** The rule's state on this Mac now (lib/switch-rules RuleState), when it has one. */
  state: string | null;
};

/** Home first, then the rules from the lowest switch point up, then the models that are off. */
export function defaultRows(
  models: readonly {
    id: string;
    pressureNow: number | null;
    state: string | null;
  }[],
  home: string | null,
  defaults: Rules,
): DefaultRow[] {
  const rows: DefaultRow[] = models.map((m) => {
    const rule = defaults[m.id]?.allowed ? defaults[m.id] : null;
    const kind = m.id === home ? 'home' : rule ? 'rule' : 'off';
    return {
      id: m.id,
      kind,
      switchAt: kind === 'rule' ? rule!.switchAt : null,
      backBelow: kind === 'rule' ? rule!.backBelow : null,
      now: m.pressureNow,
      state: kind === 'rule' ? m.state : null,
    };
  });
  const order = { home: 0, rule: 1, off: 2 };
  return rows.sort(
    (a, b) =>
      order[a.kind] - order[b.kind] ||
      (a.switchAt ?? 0) - (b.switchAt ?? 0) ||
      a.id.localeCompare(b.id),
  );
}

/** 0.6 → "0.6", 0.75 → "0.75", 2 → "2", 0.021 → "0.02": the Overview's one text for Load. */
export function loadText(n: number | null): string {
  return n == null ? '—' : pressureText(n);
}

/** The state chip: only what needs a glance. */
export function stateChip(state: string | null): string | null {
  switch (state) {
    case 'away':
      return 'On now';
    case 'armed':
      return 'Switching';
    case 'building':
      return 'Building';
    default:
      return null;
  }
}

/** A name that fits one phone row: "PrismML Bonsai 2 27B" → "Bonsai 2 27B", "Qwen 3.6 35B A3B" →
 * "Qwen 3.6 35B", "Nemotron 3.5 Lightning" → "Nemotron 3.5". */
export function compactName(name: string): string {
  return (
    name
      .replace(/^PrismML /, '')
      .replace(/ (A\d+B|Instruct|Lightning)\b/g, '')
      .trim() || name
  );
}
