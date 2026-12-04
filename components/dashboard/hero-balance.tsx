'use client';
// One small line in the Pulse card's top-right corner, under Model controls: "Balance $12.34
// · Lifetime $56.78" (Andrew, Oct 6 round 2, then round 3: "literally just in the corner"),
// the Balance and Lifetime tiles' detail behind its ⓘ (lib/hero-balance).
import { InfoTip } from './info-tip';
import { age, money, num } from './shared';
import { balanceInfo, balanceLine, type AccountMoney } from '@/lib/hero-balance';

export function HeroBalanceLine({
  account,
  updatedAt,
  at,
}: {
  account?: AccountMoney;
  /** When Darkbloom last confirmed the balance. */
  updatedAt?: number | null;
  /** The snapshot's clock, for the age. */
  at: number;
}) {
  return (
    <p className="pulse-side-balance">
      <span>{balanceLine(account, money)}</span>
      <InfoTip label="About your balance">
        <p>{balanceInfo(account, age(updatedAt, at), num)}</p>
      </InfoTip>
    </p>
  );
}
