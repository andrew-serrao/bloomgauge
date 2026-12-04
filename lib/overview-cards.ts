'use client';
import { useEffect, useSyncExternalStore } from 'react';

// Overview's attention cards (a problem, or a setup step or suggestion) say here while they
// are on screen, so an optional card (the GitHub star card) can stay out of their way. Page
// state only: nothing is stored or sent. A card added later that needs attention should call
// useOverviewCard too.
//
// The optional one-time cards (the anonymous usage data ask, the GitHub star card, "Have
// another Mac?") wait their turn on the Mac: a fixed order, never two on the same day
// (native/one_time_cards.py, each card's status.waiting). The page also keeps a turn, so two
// never stack while their replies refresh: at most one is on screen, and it keeps its turn
// until it closes or stops wanting to show (an attention card came up, Overview was left).
// Each asks with useOneTimeTurn.

const showing = new Map<string, number>();
const listeners = new Set<() => void>();
let turn: string | null = null;
const notify = () => {
  for (const listener of [...listeners]) listener();
};

/** One more (or one fewer) copy of card `id` on screen. Returns the undo. */
export function showOverviewCard(id: string): () => void {
  showing.set(id, (showing.get(id) ?? 0) + 1);
  notify();
  let shown = true;
  return () => {
    if (!shown) return;
    shown = false;
    const left = (showing.get(id) ?? 1) - 1;
    if (left > 0) showing.set(id, left);
    else showing.delete(id);
    notify();
  };
}

/** How many kinds of attention card are on screen now. */
export const overviewCardsShowing = () => showing.size;

export function subscribeOverviewCards(listener: () => void) {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

/** Call from an attention card with whether it is showing right now. */
export function useOverviewCard(id: string, shown: boolean) {
  useEffect(() => (shown ? showOverviewCard(id) : undefined), [id, shown]);
}

export function useOverviewCardsShowing() {
  return useSyncExternalStore(
    subscribeOverviewCards,
    overviewCardsShowing,
    () => 0,
  );
}

/** The one-time card on screen now (null: none). */
export const oneTimeTurn = () => turn;

/** One-time card `id` would show: it takes the turn if nobody has it. True while it has it. */
export function claimOneTimeTurn(id: string): boolean {
  if (turn === null) {
    turn = id;
    notify();
  }
  return turn === id;
}

/** One-time card `id` no longer shows: the next card that would show takes the turn. */
export function releaseOneTimeTurn(id: string) {
  if (turn !== id) return;
  turn = null;
  notify();
}

/**
 * One-time card `id` would show: take the turn now, or as soon as it is free. Returns the undo,
 * for when the card no longer would show (closed, an attention card came up, Overview left).
 */
export function waitForOneTimeTurn(id: string): () => void {
  const ask = () => void claimOneTimeTurn(id);
  ask();
  const stop = subscribeOverviewCards(ask);
  return () => {
    stop();
    releaseOneTimeTurn(id);
  };
}

/** Call from a one-time card with whether it would show; render it only while this is true. */
export function useOneTimeTurn(id: string, wanted: boolean): boolean {
  const holder = useSyncExternalStore(
    subscribeOverviewCards,
    oneTimeTurn,
    () => null,
  );
  useEffect(() => (wanted ? waitForOneTimeTurn(id) : undefined), [id, wanted]);
  return wanted && holder === id;
}
