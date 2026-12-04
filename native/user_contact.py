"""The contact details Stay in touch saved (beta 56 and earlier), removed once.

Stay in touch let a user give BloomGauge's developer an email or Slack handle, with consent; the
website (bloomformac.com) kept it under a per-install id and secret. It left the app in beta 56,
and its page and /api/contact went in 58. What stays is the removal: on start, a contact saved
before is deleted from the website, then forgotten here (retire).
"""

import json
import logging
import re
import urllib.error
import urllib.request

ENDPOINT = 'https://bloomformac.com/api/contact/v1'
CACHE_KEY = 'user-contact-v1'
TIMEOUT = 15
MAX_CONTACT = 254
EMAIL = re.compile(r'[^\s@]{1,64}@[^\s@]{1,189}\.[^\s@.]{2,63}')
SLACK = re.compile(r'@[^\s@][^@]{0,79}')

log = logging.getLogger('bloom.contact')


def kind(contact):
    """'email', 'slack' or None. Slack handles start with @."""
    if type(contact) is not str or not 0 < len(contact) <= MAX_CONTACT:
        return None
    if any(ord(c) < 32 or ord(c) == 127 for c in contact):
        return None
    if EMAIL.fullmatch(contact):
        return 'email'
    if SLACK.fullmatch(contact) and contact == contact.strip():
        return 'slack'
    return None


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _transport(method, url, body, headers, timeout):
    # Fixed destination, no redirects (the secret can't follow one), no proxy,
    # and only the status code is read.
    if url != ENDPOINT or method != 'DELETE':
        raise ValueError('Unsupported contact request.')
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
    request = urllib.request.Request(
        url, data=body, headers={**headers, 'User-Agent': 'BloomContact/1.0'}, method=method
    )
    try:
        with opener.open(request, timeout=timeout) as response:
            return response.status
    except urllib.error.HTTPError as error:
        code = error.code
        error.close()
        return code


class UserContact:
    def __init__(self, history, network_enabled=True, transport=None):
        self.history = history
        self.network_enabled = network_enabled
        self.transport = transport or _transport

    def _saved(self):
        saved = self.history.cache(CACHE_KEY)
        if (
            type(saved) is dict
            and kind(saved.get('contact'))
            and type(saved.get('id')) is str
            and re.fullmatch(r'[0-9a-f]{32}', saved['id'])
            and type(saved.get('secret')) is str
            and re.fullmatch(r'[0-9a-f]{64}', saved['secret'])
        ):
            return saved
        return None

    def _send(self, method, payload, secret):
        body = json.dumps(payload, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
        try:
            code = self.transport(
                method,
                ENDPOINT,
                body,
                {'Content-Type': 'application/json', 'Authorization': 'Bearer ' + secret},
                TIMEOUT,
            )
        except Exception:
            code = None
        return code

    def retire(self):
        """On start, a saved contact is removed once: the website's copy first (204 or 404 both
        mean it no longer holds it), then this Mac's. Quiet: no UI; the log says what happened,
        never the contact. If the website doesn't confirm, it stays saved and the next start
        tries again. Returns 'none', 'removed', 'failed' or 'unavailable'."""
        saved = self._saved()
        if not saved:
            return 'none'
        if not self.network_enabled:
            return 'unavailable'
        if self._send('DELETE', {'schema': 1, 'id': saved['id']}, saved['secret']) not in (204, 404):
            log.info('Saved contact not removed yet (Stay in touch is gone); trying next start')
            return 'failed'
        self.history.cache(CACHE_KEY, {})
        log.info('Saved contact removed here and on the website (Stay in touch is gone)')
        return 'removed'
