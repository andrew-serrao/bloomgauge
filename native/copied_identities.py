"""What a copied install must not keep (Oct 23 2026).

A disk image or restore that carries BloomGauge's data to another Mac also carries the random
IDs and links that tell the website one Mac from another. Every Mac made from one image would
send as the same contributor (pooled pay summaries, usage reports) or write to the same Browser
View page. When installation.installation_id finds its data on other hardware it calls `reset`,
so each Mac starts with its own.

Nothing is sent: the website's copies belong to the Mac the data came from, so no delete is
asked for here. The choice to share pooled pay summaries is kept (it was made for this install)
with a new ID and secret; Browser View and usage reports go back to off, and the person turns
them on again.
"""

import logging
import secrets
import time

from browser_view import CACHE_KEY as BROWSER_VIEW_KEY
from pay_sharing import CACHE_KEY as PAY_SHARING_KEY
from pay_sharing import deleting, valid_auto, valid_on
from usage_reporting import STATE_FILENAME as USAGE_STATE

log = logging.getLogger('bloom.installation')


def reset(history, usage_directory=None, now=None):
    """Forget this install's website identities. Returns the names of what was reset."""
    now = time.time() if now is None else now
    done = []
    saved = history.cache(PAY_SHARING_KEY)
    if isinstance(saved, dict):
        if valid_on(saved) or valid_auto(saved):
            # Still sharing (or following anonymous usage data): a new ID and secret, and nothing
            # said to have been sent under them.
            history.cache(
                PAY_SHARING_KEY,
                {
                    **{k: v for k, v in saved.items() if k not in ('tried', 'deleteAt')},
                    'id': secrets.token_hex(16),
                    'secret': secrets.token_hex(32),
                    'lastSentAt': None,
                    'attemptAt': None,
                    'since': now,
                },
            )
            done.append('pay-sharing')
        elif deleting(saved):
            # An off waiting to delete the original Mac's copy: that copy is not this Mac's.
            history.cache(PAY_SHARING_KEY, {'enabled': False, 'changedAt': now})
            done.append('pay-sharing')
    if isinstance(history.cache(BROWSER_VIEW_KEY), dict):
        history.cache(BROWSER_VIEW_KEY, {'on': False, 'token': None, 'revoke': []})
        done.append('browser-view')
    if usage_directory is not None:
        try:
            (usage_directory / USAGE_STATE).unlink()
            done.append('usage-reporting')
        except FileNotFoundError:
            pass
        except OSError:
            log.warning('Could not forget the copied usage report ID.')
    if done:
        log.info('Install data came from another Mac: reset %s.', ', '.join(done))
    return done
