"""Tiny jobs: requests so small they pay next to nothing.

On Oct 23, 2026 the Mac's Gemma got 1-token jobs (15 prompt tokens, 1 out, $0.00000085 at list
price, paid as 1 micro-dollar) at 30-80% of its jobs an hour, while a normal Gemma job pays about
150 micro-dollars. They add job count, not pay. Pay tells them apart on every credits table
without token counts: a job that paid TINY_MICRO_USD or less is tiny.

The pay test already runs on dollars. What tiny jobs distort is anything that counts jobs as
evidence or demand, and what the app says about them, so readers split the count with this module
and say so (optimizer_store.tiny_jobs reads it for the Overview, GET /api/optimizer?view=zones).
"""

TINY_MICRO_USD = 2
WINDOW_SECONDS = 3600
MIN_JOBS = 20  # fewer jobs in the window say nothing
MIN_SHARE = 0.3  # tiny jobs at least this share of them: the traffic is "on"


def is_tiny(micro_usd):
    """A paid job (not a refund) that paid TINY_MICRO_USD or less."""
    return isinstance(micro_usd, (int, float)) and 0 <= micro_usd <= TINY_MICRO_USD


def summarize(jobs, tiny, seconds=WINDOW_SECONDS, base_usd=0.0, base_rows=0):
    """{'jobs', 'tiny', 'share', 'seconds', 'on', 'baseUsd', 'baseRows'} from the counts of an
    unrefunded job window and the base rewards paid in it (they are not jobs: Darkbloom pays one
    every 5 minutes it settles, and from Oct 23 they were bigger than job pay)."""
    jobs = max(0, int(jobs or 0))
    tiny = min(jobs, max(0, int(tiny or 0)))
    share = tiny / jobs if jobs else 0.0
    base_usd = float(base_usd) if isinstance(base_usd, (int, float)) and base_usd == base_usd else 0.0
    return {
        'jobs': jobs,
        'tiny': tiny,
        'share': round(share, 3),
        'seconds': seconds,
        'on': jobs >= MIN_JOBS and share >= MIN_SHARE,
        'baseUsd': round(max(0.0, base_usd), 6),
        'baseRows': max(0, int(base_rows or 0)),
    }
