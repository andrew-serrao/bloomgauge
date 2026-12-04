// The hero's balance line (Andrew, Oct 6 round 2: "the available balance bar takes up far too
// much space for what it conveys"; round 3: "literally just in the corner"): "Balance $12.34
// · Lifetime $56.78" as one small line in the card's top-right corner, under Model controls,
// the Balance and Lifetime tiles' own words behind its ⓘ. The tiles
// stay in Edit layout for anyone who wants them back. Never a wrong figure: an unknown
// balance reads "—", never $0.

export type AccountMoney = {
  balance: number | null | undefined;
  lifetime: number | null | undefined;
  /** Credited entries on the account. */
  count?: number | null;
};

type Money = (n: number | null | undefined) => string;
type Num = (n: number | null | undefined) => string;

/** Lifetime is shown only when it differs from the balance (nothing withdrawn yet: one
 * figure says it all) and is known. */
export function lifetimeShown(account: AccountMoney | undefined): boolean {
  if (!account || account.lifetime == null) return false;
  if (!Number.isFinite(account.lifetime)) return false;
  return account.lifetime !== account.balance;
}

/** "Balance $12.34 · Lifetime $56.78", or "Balance $12.34", or "Balance —". */
export function balanceLine(
  account: AccountMoney | undefined,
  money: Money,
): string {
  const balance = `Balance ${money(account?.balance)}`;
  return lifetimeShown(account)
    ? `${balance} · Lifetime ${money(account?.lifetime)}`
    : balance;
}

/** The ⓘ: what the Balance tile said (and the Lifetime tile, when it showed), `synced` being
 * the age of the last confirmation ("Just now", "2 min ago"). */
export function balanceInfo(
  account: AccountMoney | undefined,
  synced: string,
  num: Num,
): string {
  const confirmed = `Balance confirmed by Darkbloom, synced every 20 s · ${synced}.`;
  if (!account || account.lifetime == null) return confirmed;
  if (!lifetimeShown(account))
    return `${confirmed} Lifetime is the same: nothing withdrawn yet · ${num(account.count)} credits.`;
  return `${confirmed} Lifetime: account total · ${num(account.count)} credited entries.`;
}
