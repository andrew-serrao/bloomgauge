// Manager Switching Rules → the model-by-model standing as the page words it (components/dashboard/
// model-standing.tsx; the rows come from native/model_standing.py).
import type { StandingRow } from './optimizer-manager';
import { usd } from './switch-rules';

export const CHIP: Partial<Record<StandingRow['state'], string>> = {
  home: 'Running',
  serving: 'Serving',
  switching: 'Switching soon',
  blocked: 'Can’t run',
};
const BY: Record<NonNullable<StandingRow['by']>, string> = {
  rule: 'your rule',
  pay: 'pay',
  trial: 'your trial',
  starved: 'no work on the model it runs',
};

/** The words under a model: what it is waiting for. Home, serving and switching say it in the chip. */
export function standingLine(row: StandingRow): string | null {
  if (row.state === 'home' || row.state === 'switching') return null;
  if (row.state === 'serving') return row.by ? `By ${BY[row.by]}` : null;
  return row.text;
}
export function ownText(row: StandingRow): string | null {
  return row.ownUsdPerHour == null ? null : `${usd(row.ownUsdPerHour)}/h`;
}
export function peerText(row: StandingRow): string | null {
  return row.peerUsdPerHour == null ? null : `${usd(row.peerUsdPerHour)}/h`;
}
export const hoursText = (h: number) =>
  `${Number(h.toFixed(h < 10 ? 1 : 0))} h`;
export const macsText = (n: number) => `${n} Mac${n === 1 ? '' : 's'}`;
/** Switch to first paid job, as it reads after "about" ("1 min", "5 min"). */
export function firstJobText(row: StandingRow): string | null {
  const s = row.firstJobSeconds;
  if (s == null) return null;
  return `${Math.max(1, Math.round(s / 60))} min`;
}
/** Whose figure it is: this Mac's median, or the default until it has switched to the model 3 times. */
export const firstJobSource = (row: StandingRow) =>
  row.firstJobOwn ? 'your Mac' : 'typical';
