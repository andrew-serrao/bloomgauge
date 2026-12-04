"""Overview's one-time cards take turns: "Earn more on this Mac?" for an existing provider
(earn_more_card.py), the quiet anonymous usage data ask on an updated Mac (feature_counts.Ask,
which also asks about pay summaries since the "Improve starting estimates" card went away in
beta 52), the GitHub star card (star_prompt.py) and "Have another Mac?" (add_another_mac.py).
One rule for all of them, kept here:

- At most one of them is on Overview at a time, and never two on the same local day.
- They queue in a fixed order, ORDER. A card waits while any card ahead of it is still open
  (it can still show), and for the rest of the day one of them was closed.
- Detailed usage data's notice (activity_sharing.py; on by default, Oct 28; first asked Oct 27: "send a prompt with this new
  update") comes right after "Earn more", ahead of the anonymous usage data ask.
- The ask comes before the star and Add another Mac cards (Andrew, Oct 7, on pay summaries:
  "fix the other cards from blocking it"): they used to hold it back until each was clicked,
  a day each. It holds the line only on a Mac with something left to ask (anonymous usage data
  neither on nor declined); a new install, or a Mac with usage sharing on, has nothing to ask,
  so the ask is retired there and the star card goes first as before.

Each card keeps its own conditions (seven days of use, three earning days and so on); this only
says whose turn it is. Each card's status() reports it as `waiting`, so the Mac and the phone
agree, and the page shows a card only while it isn't waiting (lib/star-prompt.ts,
lib/add-another-mac.ts, components/dashboard/feature-counts.tsx).

A card in ORDER has `enabled`, `available`, `lock` and `state` (with `closed` and `closedAt`),
and may have `retired()`: true when it never shows again for a reason of its own.

Local only: reads the cards' kept choices and changes nothing.
"""

import datetime

# Collector attributes, first in line first.
ORDER = ('earn_more_card', 'activity_sharing', 'feature_counts_ask', 'star_prompt', 'add_another_mac')


def local_day(at):
    """The local calendar day of a time.time() value."""
    return datetime.date.fromtimestamp(at)


def holds_line(card, today):
    """A card ahead holds the line while it can still show, and for the rest of the day it was
    closed. One that never shows doesn't: missing, off (setup preview), its saved choice
    unreadable, or retired."""
    if card is None or not card.enabled:
        return False
    with card.lock:
        if not card.available:
            return False
        if card.state['closed']:
            return local_day(card.state['closedAt']) == today
    retired = getattr(card, 'retired', None)
    return not (retired is not None and retired())


def waiting(collector, name, now):
    """Card `name` waits its turn: a card ahead of it in ORDER is still open, or was closed
    today. `now` is a time.time() value."""
    today = local_day(now)
    ahead = ORDER[: ORDER.index(name)]
    return any(holds_line(getattr(collector, card, None), today) for card in ahead)
