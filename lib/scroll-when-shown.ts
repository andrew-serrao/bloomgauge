/** Scrolls to a card on a screen that is still opening: after a screen switch, a section that
 * renders only once opened, or a tab mounting for the first time. Looks every `delayMs` until
 * the card is laid out (a hidden screen or closed section has no boxes), for up to `tries`
 * looks, then gives up quietly. Instant by default: a smooth scroll started right after the
 * screen switch restores its own scroll position can be dropped (seen in Chrome). */
export function scrollWhenShown(
  find: () => Element | null | undefined,
  options: ScrollIntoViewOptions = { block: 'start', behavior: 'instant' },
  {
    tries = 40,
    delayMs = 50,
    schedule = (look: () => void, ms: number): unknown => setTimeout(look, ms),
    /** True once the look should stop (the person started scrolling): no scroll after it. */
    cancelled = (): boolean => false,
  } = {},
) {
  let left = tries;
  const look = () => {
    if (cancelled()) return;
    const element = find();
    if (element && element.getClientRects().length > 0)
      element.scrollIntoView(options);
    else if (--left > 0) schedule(look, delayMs);
  };
  // After the click's render, once the screen switch has restored its scroll position.
  schedule(look, 0);
}
