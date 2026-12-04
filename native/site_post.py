"""What the app's small anonymous senders to bloomformac.com share: anonymous setup counts
(setup_counts.py) and anonymous feature counts (feature_counts.py).

- post(): one POST by the rules of the app's other bloomformac.com senders (usage_reporting,
  support_reports): a fixed address, normal system TLS validation, no proxy, no redirects, and
  no response body read. Returns the HTTP status; raises when there is no answer. Never log
  response bodies, headers or raw errors.
- send(): the same for another method (browser_view.py's PUT and DELETE).
- outcome(): what an answer means. A 2xx (204 by contract) counted it. 400, or another 4xx,
  refuses it for good. 404 (not deployed yet), 408, 429, 5xx, a redirect or no answer: try again
  later (at most once a day, for a week: RETRY_SECONDS, BUDGET_SECONDS).
- app_version(): the app's CFBundleShortVersionString, the only thing besides the counts that
  either sender sends. None when run from source, so a source checkout never sends anything.
"""

from pathlib import Path
import plistlib
import re
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parent
VERSION = re.compile(r'\d{1,3}\.\d{1,3}\.\d{1,4}')
RETRY_SECONDS = 86400  # at most one try a day while the site doesn't count them
BUDGET_SECONDS = 7 * 86400  # for a week, then dropped
COUNTED, REFUSED, LATER = 'counted', 'refused', 'later'


def outcome(status):
    """COUNTED (2xx), REFUSED (a 4xx other than 404, 408 and 429) or LATER (anything else,
    including None: no answer)."""
    if type(status) is not int:
        return LATER
    if 200 <= status < 300:
        return COUNTED
    if 400 <= status < 500 and status not in (404, 408, 429):
        return REFUSED
    return LATER


def app_version(resources=ROOT):
    """The app's CFBundleShortVersionString, or None (a run from source sends nothing)."""
    try:
        info = plistlib.loads((Path(resources).parent / 'Info.plist').read_bytes())
        value = info.get('CFBundleShortVersionString')
    except (OSError, ValueError, TypeError, AttributeError):
        return None
    return value if isinstance(value, str) and VERSION.fullmatch(value) else None


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def post(url, body, headers, timeout, user_agent):
    """One POST of `body` to `url` (the caller checks it is its own fixed address). Returns the
    HTTP status; raises when there is no answer."""
    return send('POST', url, body, headers, timeout, user_agent)


def send(method, url, body, headers, timeout, user_agent):
    """One request by post()'s rules with another method (PUT, DELETE; `body` None for none)."""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    request = urllib.request.Request(
        url, data=body, headers={**headers, 'User-Agent': user_agent}, method=method
    )
    try:
        with opener.open(request, timeout=timeout) as response:
            return response.status
    except urllib.error.HTTPError as error:
        code = error.code
        error.close()
        return code
