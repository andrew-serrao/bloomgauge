"""Private phone access through Tailscale Serve; no public listener or Funnel.

The separate loopback listener trusts Serve's identity headers only after an
explicit local enable, and only for the account that owns this Mac's node.

Any local program can connect to 127.0.0.1 and set those headers itself, so Serve
proxies to a random path prefix (the secret) that the listener requires and strips.
The secret lives only in remote-access.json (0600) and Tailscale's Serve config,
which other non-admin accounts on the Mac can't read. A Unix socket target would be
stronger, but the sandboxed Tailscale network extension can't connect to one in the
user's folders ("operation not permitted", Sep 26 2026).

A tagged Mac (Self.Tags in `tailscale status --json`) has no owner: its Self.UserID is
Tailscale's tagged-devices placeholder, never a person, while Serve's Tailscale-User-Login is the
phone's real login (1.36.73 report: every request refused as "not the owner"). Phone access on a
tagged Mac needs an explicit list of allowed logins, saved with the secret: each a person with an
untagged device in this tailnet when it was entered. Only an exact listed login passes; an empty
login (Funnel, or a request from a tagged device, which Serve sends without one) never does. A Mac
tagged or untagged since setup is refused until it is set up again, so trust never widens.
"""

import copy
import email.header
import json
import logging
import os
import pathlib
import re
import secrets
import subprocess
import threading
import time
import uuid
from urllib.parse import urlsplit

from bloom_log import Throttle

# The Tailscale Serve HTTPS port phone access uses unless the person picks another; every setup
# from before the choice (no 'port' saved) is on it.
HTTPS_PORT = 8443
# The ports Phone access setup offers. Tailscale Serve (not Funnel) takes any HTTPS port: its CLI
# checks only that the port is 1-65535, and only Funnel is held to 443, 8443 and 10000 ("port %d
# is not allowed for funnel", Tailscale 1.102.3). A custom port must be 1024-65535, never a system
# service's port, and never 5252 (Tailscale's own web interface).
PHONE_PORTS = (8443, 443, 10000)
CUSTOM_PORTS = range(1024, 65536)
RESERVED_PORTS = frozenset({5252})
SECRET = re.compile(r'[A-Za-z0-9_-]{32}')
# A failed re-point (Tailscale busy or disconnected) is retried at most this often.
REPOINT_SECONDS = 60
# Phone requests are trusted only this long after the last good Tailscale check. One failed
# check (the CLI busy or timing out) keeps that trust, never past this; a second in a row, or
# a check that says the Mac is disconnected or the account changed, ends it at once.
TRUST_SECONDS = 35
# How often the Tailscale check runs: every 5 s while phone access is on (trust depends on it),
# every 30 s while it is off (nothing trusts it; enabling and turning off refresh at once).
CHECK_SECONDS = 5
IDLE_CHECK_SECONDS = 30
# A phone refused as not the owner (or not an allowed login) is shown on the Mac this long.
REFUSED_SECONDS = 600
# What identifies this Mac's Tailscale node to phone trust (identity()'s keys).
IDENTITY = ('host', 'owner', 'tagged')

log = logging.getLogger('bloom.remote')


class CheckFailed(ValueError):
    """The Tailscale CLI failed or timed out. The message is for the person; `reason` is for
    bloom.log (the command and exit code, never its output)."""

    def __init__(self, message, reason):
        super().__init__(message)
        self.reason = reason


def tailscale_binary():
    for value in (
        '/Applications/Tailscale.app/Contents/MacOS/Tailscale',
        '/Applications/Tailscale.app/Contents/MacOS/tailscale',
        '/usr/local/bin/tailscale',
        '/opt/homebrew/bin/tailscale',
    ):
        if os.path.isfile(value) and os.access(value, os.X_OK):
            return value
    return None


def identity(status):
    """This Mac's address and owner as Tailscale reports them, or None. A tagged Mac has no
    owner ('owner' None, 'tagged' True): its Self.UserID is the tagged-devices placeholder."""
    node = status.get('Self') or {}
    host = str(node.get('DNSName', '')).rstrip('.').lower()
    if status.get('BackendState') != 'Running' or not re.fullmatch(
        r'[a-z0-9-]+\.[a-z0-9.-]+\.ts\.net', host
    ):
        return None
    if node.get('Tags'):
        return {'host': host, 'owner': None, 'tagged': True}
    user = (status.get('User') or {}).get(str(node.get('UserID')), {})
    login = user.get('LoginName', '') if isinstance(user, dict) else ''
    if not login:
        return None
    return {'host': host, 'owner': login}


LOGIN = re.compile(r'[^\s@]{1,128}@[^\s@]{1,125}')


def plain_login(value):
    """A person's Tailscale login (name@example.com, name@github, name@passkey): never the
    tagged-devices placeholder or a device name, which have no @."""
    return isinstance(value, str) and value.isprintable() and bool(LOGIN.fullmatch(value))


def known_logins(status):
    """Logins of the people Tailscale shows this Mac (the User map in status --json) who have at
    least one untagged device here. A tagged device's UserID is never counted as a person."""
    users = status.get('User')
    peers = status.get('Peer')
    nodes = [status.get('Self'), *(peers.values() if isinstance(peers, dict) else ())]
    people = {
        str(n.get('UserID'))
        for n in nodes
        if isinstance(n, dict) and not n.get('Tags') and n.get('UserID') is not None
    }
    return {
        user['LoginName']
        for key, user in (users.items() if isinstance(users, dict) else ())
        if str(key) in people and isinstance(user, dict) and plain_login(user.get('LoginName'))
    }


def allowed_login(text, status):
    """The login typed on a tagged Mac, spelled as Tailscale spells it; plain words otherwise."""
    login = text.strip() if isinstance(text, str) else ''
    if not login:
        raise ValueError(
            'This Mac is tagged in Tailscale, so enter the Tailscale login your phone uses.'
        )
    if len(login) > 254 or not plain_login(login):
        raise ValueError('That isn’t a Tailscale login. It looks like name@example.com.')
    known = known_logins(status)
    if login in known:
        return login
    same = [k for k in known if k.lower() == login.lower()]
    if len(same) == 1:
        return same[0]
    raise ValueError(
        'Tailscale doesn’t know that login in your tailnet. Check the spelling, sign in to '
        'Tailscale on your phone with it, then try again.'
    )


def saved_logins(config):
    """The allowed logins saved on a tagged Mac, or None when there is no valid list."""
    logins = config.get('logins')
    if (
        not isinstance(logins, list)
        or not 1 <= len(logins) <= 10
        or not all(plain_login(x) for x in logins)
    ):
        return None
    return tuple(logins)


def fits(config, who):
    """Whether saved phone settings still fit what Tailscale reports now. Being tagged is part
    of the identity: a Mac tagged or untagged since setup must be set up again."""
    if config.get('host') != who['host'] or saved_port(config) is None:
        return False
    if who.get('tagged'):
        return (
            config.get('tagged') is True
            and config.get('owner') is None
            and saved_logins(config) is not None
        )
    return (
        'tagged' not in config
        and 'logins' not in config
        and config.get('owner') == who['owner']
    )


def changed_detail(config, who):
    if who.get('tagged') and config.get('tagged') is not True:
        return (
            'Phone access needs your Tailscale login on this tagged Mac. Enter it below, then '
            'enable phone access again.'
        )
    if not who.get('tagged') and config.get('tagged') is True:
        return (
            'This Mac is no longer tagged in Tailscale. Enable phone access again to use its owner '
            'account.'
        )
    return (
        'The Tailscale account or address changed. Enable again on this Mac to use the new '
        'account.'
    )


def login_domain(login):
    """The part of a refused login the Mac may show (never the whole login), or None."""
    domain = login.rpartition('@')[2].lower() if '@' in login else ''
    return domain if re.fullmatch(r'[a-z0-9][a-z0-9.-]{0,99}', domain) else None


def allowed_port(value):
    """The explicit set of Serve ports phone access (and a peer Mac's address) may use."""
    return (
        type(value) is int
        and value not in RESERVED_PORTS
        and (value in PHONE_PORTS or value in CUSTOM_PORTS)
    )


def saved_port(config):
    """The saved Serve port (8443 for setups from before the choice), or None when the saved
    value isn't an allowed port."""
    port = config.get('port', HTTPS_PORT)
    return port if allowed_port(port) else None


def authorities(host, port):
    """The Host values a request through Serve on `port` carries. 443 is HTTPS's default, so
    browsers leave it out."""
    return (host, f'{host}:443') if port == 443 else (f'{host}:{port}',)


def peerapi_ports(status):
    """The ports Tailscale itself listens on for this Mac (its peer API, for Taildrop)."""
    urls = (status.get('Self') or {}).get('PeerAPIURL')
    ports = set()
    for value in urls if isinstance(urls, list) else ():
        try:
            port = urlsplit(value).port
        except (TypeError, ValueError, AttributeError):
            continue
        if port:
            ports.add(port)
    return ports


PORT_CHOICE = 'Choose port 8443, 443 or 10000, or a port from 1024 to 65535.'


def port_in_use(port):
    return (
        f'Tailscale port {port} on this Mac is already used by another service. BloomGauge left '
        'it alone. Pick another port.'
    )


def new_secret():
    return secrets.token_urlsafe(24)


def serve_slot(config, host, target, listener=None, port=HTTPS_PORT):
    """What holds Serve's HTTPS `port` on this Mac. Never overwrite another service or accept a
    public Funnel configuration: anything but BloomGauge's own slot is 'conflict'.

    'stale' is BloomGauge's own slot pointing at this listener with an older or missing
    secret (phone access set up before 1.36.54); BloomGauge may re-point it."""
    authority = f'{host}:{port}'
    tcp = (config.get('TCP') or {}).get(str(port))
    web = {k: v for k, v in (config.get('Web') or {}).items() if k.endswith(f':{port}')}
    public = any(v for k, v in (config.get('AllowFunnel') or {}).items() if k.endswith(f':{port}'))
    if public:
        return 'conflict'
    if not tcp and not web:
        # Foreground Serve configurations can also own the same port.
        for child in (config.get('Foreground') or {}).values():
            if serve_slot(child, host, target, port=port) != 'empty':
                return 'conflict'
        return 'empty'
    if tcp == {'HTTPS': True} and web == {authority: {'Handlers': {'/': {'Proxy': target}}}}:
        return 'ours'
    if listener and tcp == {'HTTPS': True} and list(web) == [authority]:
        handlers = web[authority].get('Handlers') if isinstance(web[authority], dict) else None
        root = handlers.get('/') if isinstance(handlers, dict) else None
        older = root.get('Proxy') if isinstance(root, dict) else None
        if (
            isinstance(older, str)
            and web[authority] == {'Handlers': {'/': {'Proxy': older}}}
            and (
                older == listener
                or older.startswith(listener + '/')
                and SECRET.fullmatch(older[len(listener) + 1 :])
            )
        ):
            return 'stale'
    return 'conflict'


def consent_url(output):
    for value in re.findall(r'https://[^\s<>\"\']+', output):
        parsed = urlsplit(value)
        if (
            parsed.hostname == 'login.tailscale.com'
            and not parsed.username
            and parsed.port in (None, 443)
        ):
            return value
    return None


class Remote:
    def __init__(self, path, port=8766, runner=None, binary=tailscale_binary):
        self.path = pathlib.Path(path)
        self.listener = f'http://127.0.0.1:{port}'
        self.binary = binary
        self.runner = runner or self.run
        self.lock = threading.RLock()
        self.operations = threading.Lock()
        self.stop = threading.Event()
        # Set when the saved config changes, so the check loop re-times itself at once.
        self.wake = threading.Event()
        self.config = {}
        self.trusted = None
        self.state = {
            'status': 'checking',
            'detail': 'Checking private phone access.',
            'url': None,
            'canEnable': False,
        }
        # When the last good Tailscale check ended (monotonic); trust lasts TRUST_SECONDS from it.
        self.checked = 0
        # Tailscale checks failed in a row, and when phone trust was lost (for the regained note).
        self.failures = 0
        self.lost = None
        # Refused phone requests: one line a minute in bloom.log.
        self.refusals = Throttle()
        # The last phone refused as not the owner: (its login's domain or None, when). Shown on
        # the Mac's Phone access screen only; bloom.log never gets the login or its domain.
        self.refused_login = None
        self.status_revision = 0
        self.status_instance = uuid.uuid4().hex
        self.operation_revision = 0
        self.pending_operations = 0
        self.auth_url = None
        self.error = None
        self.repointed = None
        # Why phone access is off when the phone listener's port could not be opened.
        self.blocked = None
        try:
            data = json.loads(self.path.read_text())
            if isinstance(data, dict):
                self.config = data
        except (OSError, ValueError):
            pass
        saved = self.config.get('secret')
        self.secret = saved if isinstance(saved, str) and SECRET.fullmatch(saved) else new_secret()
        if self.config.get('enabled') and saved != self.secret:
            # Phone access set up before the secret existed: the refresh loop moves Serve to it.
            try:
                self.persist(dict(self.config, secret=self.secret))
            except OSError:
                pass

    @property
    def target(self):
        return f'{self.listener}/{self.secret}'

    def phone_path(self, path):
        """The request path without the secret prefix, or None when it's missing."""
        prefix = '/' + self.secret + '/'
        if not isinstance(path, str) or not secrets.compare_digest(
            path[: len(prefix)].encode(), prefix.encode()
        ):
            return None
        return path[len(prefix) - 1 :]

    def run(self, args):
        env = dict(os.environ, TAILSCALE_BE_CLI='1')
        try:
            p = subprocess.run(
                [self.binary(), *args], capture_output=True, text=True, timeout=12, env=env
            )
            return p.returncode, p.stdout, p.stderr
        except subprocess.TimeoutExpired as e:

            def decoded(v):
                return v.decode(errors='replace') if isinstance(v, bytes) else v or ''

            return 124, decoded(e.stdout), decoded(e.stderr)

    def read(self, args):
        code, output, error = self.runner(args)
        if code:
            outcome = 'timed out' if code == 124 else f'exited {code}'
            raise CheckFailed(
                'Open Tailscale on this Mac and connect, then try again.',
                f'tailscale {" ".join(args[:2])} {outcome}',
            )
        value = json.loads(output)
        if not isinstance(value, dict):
            raise ValueError('Tailscale returned an unreadable status. Try again.')
        return value

    def persist(self, data):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix('.tmp')
        fd = os.open(temporary, os.O_CREAT | os.O_TRUNC | os.O_WRONLY, 0o600)
        with os.fdopen(fd, 'w') as f:
            json.dump(data, f)
        os.replace(temporary, self.path)
        self.config = data
        self.wake.set()

    def refresh(self):
        with self.operations:
            return self._refresh()

    def _refresh(self):
        state = {
            'status': 'missing',
            'detail': 'Install Tailscale on your Mac and phone to connect privately.',
            'url': None,
            'canEnable': False,
            'enabled': bool(self.config.get('enabled')),
            'authURL': self.auth_url,
            'error': self.error,
        }
        trusted = None
        # Why the Tailscale check itself failed (None when it answered), what Tailscale
        # reported, and the identity it reported before failing (if it got that far).
        failure, backend, seen = None, None, None
        try:
            if self.blocked:
                state.update(status='blocked', detail=self.blocked)
            elif self.binary():
                status = self.read(['status', '--json'])
                backend = status.get('BackendState')
                who = seen = identity(status)
                state.update(
                    status='disconnected',
                    detail='Open Tailscale on your Mac and sign in or reconnect.',
                )
                if who:
                    if who.get('tagged'):
                        state['tagged'] = True
                    else:
                        state['owner'] = who['owner']
                    enabled = bool(self.config.get('enabled'))
                    fit = enabled and fits(self.config, who)
                    # The saved port when phone access is on; setup picks one otherwise.
                    port = saved_port(self.config) if enabled else None
                    serve = self.read(['serve', 'status', '--json'])
                    slot = (
                        serve_slot(serve, who['host'], self.target, self.listener, port)
                        if port
                        else None
                    )
                    if (
                        slot == 'stale'
                        and fit
                        and (
                            self.repointed is None
                            or time.monotonic() - self.repointed >= REPOINT_SECONDS
                        )
                    ):
                        self.repointed = time.monotonic()
                        self.runner(['serve', '--bg', f'--https={port}', '--yes', self.target])
                        serve = self.read(['serve', 'status', '--json'])
                        slot = serve_slot(serve, who['host'], self.target, self.listener, port)
                    # The offered ports another Serve configuration on this Mac already holds.
                    taken = [
                        p
                        for p in PHONE_PORTS
                        if serve_slot(serve, who['host'], self.target, self.listener, p)
                        == 'conflict'
                    ]
                    state.update(
                        status='off',
                        # On a tagged Mac the login field below says why it's needed.
                        detail=(
                            'Tailscale port 8443 is already used by another service on this '
                            'Mac. Its settings have been left intact. Pick another port below.'
                            if port is None and HTTPS_PORT in taken
                            else 'Ready to connect your phone.'
                        ),
                        canEnable=True,
                        port=port,
                        portsInUse=taken,
                    )
                    if slot == 'conflict':
                        state.update(
                            status='conflict',
                            detail=f'Tailscale port {port} is already configured for another service. Its settings have been left intact. Pick another port and enable phone access again.',
                        )
                    elif self.config.get('enabled') and not fit:
                        state.update(status='changed', detail=changed_detail(self.config, who))
                    elif self.config.get('enabled') and slot == 'ours':
                        logins = saved_logins(self.config) if who.get('tagged') else None
                        trusted = dict(who, logins=logins or (who['owner'],), port=port)
                        state.update(
                            status='enabled',
                            detail=(
                                'Private access is on for devices signed in to Tailscale as '
                                + ', '.join(logins)
                                + '.'
                                if logins
                                else 'Private access is on for devices signed in to your Tailscale account.'
                            ),
                            url=f'https://{who["host"]}:{port}',
                            canEnable=False,
                        )
                        if logins:
                            state['logins'] = list(logins)
                    elif self.auth_url:
                        state.update(
                            status='needs_https',
                            detail='Finish enabling HTTPS in Tailscale, then select Enable phone access again.',
                        )
        except (OSError, ValueError, TypeError, KeyError) as error:
            failure = getattr(error, 'reason', None) or type(error).__name__
            state.update(
                status='disconnected',
                detail='Open Tailscale on this Mac and connect, then try again.',
            )
        now = time.monotonic()
        with self.lock:
            was, since = self.trusted, now - self.checked
            # One failed check keeps the phone's trust (the same owner and address, never a new
            # one) until TRUST_SECONDS after the last good check; authorize() enforces that end.
            kept = bool(
                failure
                and was
                and self.failures == 0
                and since < TRUST_SECONDS
                and self.config.get('enabled')
                and (seen is None or all(seen.get(k) == was.get(k) for k in IDENTITY))
            )
            self.failures = failures = self.failures + 1 if failure else 0
            if not kept:
                self.state, self.trusted, self.checked = state, trusted, now
            lost, regained = bool(was and not self.trusted), None
            if lost:
                self.lost = now
            elif self.trusted and self.lost is not None:
                regained, self.lost = now - self.lost, None
            self.status_revision += 1
        if kept:
            log.info(
                'Tailscale check failed (%s); phone access continues for up to %.0f s.',
                failure,
                TRUST_SECONDS - since,
            )
        elif lost:
            # Every phone request is refused (403) until a later check trusts it again.
            if not failure:
                why = 'status %s' % state['status'] + (f', Tailscale {backend}' if backend else '')
            elif failures > 1:
                why = f'{failure}, the second failed check in a row'
            elif since >= TRUST_SECONDS:
                why = f'{failure}, no good check for {since:.0f} s'
            else:
                why = f'{failure}, after Tailscale reported a different identity'
            log.warning('Phone access paused: %s.', why)
        elif regained is not None:
            log.info('Phone access trusted again after %.0f s.', regained)
        return self.snapshot()

    def block(self, notice):
        """The phone listener's port could not be opened (another app holds it). Tailscale Serve
        forwards to that fixed port, so phone access stays off with `notice`; Enable says why,
        and Turn off still works."""
        self.blocked = notice
        return self.refresh()

    def slot(self, who, port):
        return serve_slot(
            self.read(['serve', 'status', '--json']), who['host'], self.target, self.listener, port
        )

    def snapshot(self, remote=False):
        with self.lock:
            result = copy.deepcopy(self.state)
            result.update(
                operationPending=self.pending_operations > 0,
                operationRevision=self.operation_revision,
                statusRevision=self.status_revision,
                statusInstance=self.status_instance,
            )
            refused = self.refused_login
        result['canManage'] = not remote
        if remote:
            result.pop('authURL', None)
            result.pop('error', None)
        elif refused and time.monotonic() - refused[1] < REFUSED_SECONDS:
            # Phone access may look on while a phone is refused: say so, with the domain only.
            result['refused'] = {'domain': refused[0]}
        return result

    def authorize(self, headers, path='?'):
        """Whether a phone request is the owner's, through this Mac's Tailscale Serve, and
        Tailscale was checked in the last TRUST_SECONDS. `path` (without the secret) is only
        for the refusal note in bloom.log."""
        with self.lock:
            trusted = copy.deepcopy(self.trusted)
            fresh = time.monotonic() - self.checked < TRUST_SECONDS
            status = self.state.get('status')
        if not trusted:
            return self.refused(path, f'phone access is {status}')
        if not fresh:
            return self.refused(path, f'no good Tailscale check in the last {TRUST_SECONDS} s')
        port = trusted.get('port', HTTPS_PORT)
        # Exact logins only: the owner on an untagged Mac, the saved list on a tagged one.
        logins = trusted.get('logins')
        if not isinstance(logins, (list, tuple)):
            logins = (trusted.get('owner'),)
        allowed = [x for x in logins if isinstance(x, str) and x]
        values = headers.get_all('Tailscale-User-Login', [])
        try:
            login = (
                str(email.header.make_header(email.header.decode_header(values[0])))
                if len(values) == 1
                else ''
            )
        except (ValueError, LookupError):
            login = ''
        if not login or login not in allowed:
            if not login:
                return self.refused(path, 'no single Tailscale login (Funnel or a tag)')
            with self.lock:
                self.refused_login = (login_domain(login), time.monotonic())
            # Never the login itself: warnings also go into diagnostics reports.
            return self.refused(
                path, 'not an allowed login' if trusted.get('tagged') else 'not the owner'
            )
        if headers.get_all('Host', []) not in [[a] for a in authorities(trusted['host'], port)]:
            return self.refused(path, 'not addressed to this Mac on port %d' % port)
        if headers.get('X-Forwarded-Proto') != 'https':
            return self.refused(path, 'not HTTPS')
        return True

    def refused(self, path, reason):
        """Note a refused phone request (403) in bloom.log, at most once a minute. Always False."""
        held = self.refusals.allow('refused')
        if held is not None:
            path = str(path).split('?')[0].replace(self.secret, '…')[:120]
            more = f' ({held} more since the last note)' if held else ''
            log.warning('Refused a phone request to %s: %s%s.', path, reason, more)
        return False

    def action(self, action, login=None, port=None):
        """'enable' or 'disable'. `login`: on a tagged Mac, the Tailscale login to allow.
        `port`: the Serve HTTPS port to enable on (HTTPS_PORT when None)."""
        # Expose queued as well as running actions. A timed-out browser must not
        # mistake a cached status response for a completed Tailscale operation.
        with self.lock:
            self.pending_operations += 1
        try:
            self._action(action, login, port)
        finally:
            with self.lock:
                self.pending_operations -= 1
                self.operation_revision += 1
        return self.snapshot()

    def _action(self, action, login=None, port=None):
        with self.operations:
            self.error = self.auth_url = None
            if action == 'disable':
                # Revoke locally first, even if Tailscale is disconnected or the CLI fails.
                previous = dict(self.config)
                self.persist({'enabled': False})
                with self.lock:
                    self.trusted = self.lost = self.refused_login = None
                was = saved_port(previous)
                if self.binary() and previous.get('host') and was:
                    try:
                        if self.slot(previous, was) in ('ours', 'stale'):
                            self.runner(['serve', '--bg', f'--https={was}', 'off'])
                    except (OSError, ValueError):
                        pass
                # A later enable gets a new secret.
                self.secret = new_secret()
                return self._refresh()
            if action != 'enable':
                raise ValueError('Unknown phone-access action.')
            port = HTTPS_PORT if port is None else port
            if not allowed_port(port):
                raise ValueError(PORT_CHOICE)
            self._refresh()
            if not self.state['canEnable']:
                raise ValueError(self.state['detail'])
            status = self.read(['status', '--json'])
            who = identity(status)
            if not who:
                raise ValueError('Connect Tailscale on this Mac first.')
            # A tagged Mac has no owner: only the login entered here, if Tailscale knows it.
            logins = [allowed_login(login, status)] if who.get('tagged') else None
            if port in peerapi_ports(status):
                raise ValueError(
                    f'Tailscale uses port {port} on this Mac for itself. Pick another port.'
                )
            if self.slot(who, port) == 'conflict':
                raise ValueError(port_in_use(port))
            code, output, error = self.runner(
                ['serve', '--bg', f'--https={port}', '--yes', self.target]
            )
            if code:
                self.auth_url = consent_url(output + '\n' + error)
                self.error = (
                    None
                    if self.auth_url
                    else 'Tailscale could not enable the connection. Check that it is connected and try again.'
                )
                return self._refresh()
            if self.slot(who, port) != 'ours':
                raise ValueError('Tailscale did not confirm a private dashboard connection.')
            # Moved to another port: BloomGauge's own slot on the old one goes, anyone else's
            # stays. Turning it off here can't fail the new setup.
            old = saved_port(self.config) if self.config.get('host') == who['host'] else None
            if old and old != port:
                try:
                    if self.slot(who, old) in ('ours', 'stale'):
                        self.runner(['serve', '--bg', f'--https={old}', 'off'])
                except (OSError, ValueError):
                    pass
            saved = dict(who, enabled=True, secret=self.secret, port=port)
            if logins:
                saved['logins'] = logins
            self.persist(saved)
            with self.lock:
                self.refused_login = None
            return self._refresh()

    def start(self):
        def loop():
            while not self.stop.is_set():
                try:
                    self.refresh()
                except Exception:
                    # Keep checking: a stopped loop would lock the phone out until a restart.
                    log.exception('Phone access check failed')
                # Turning phone access on wakes this at once, so a 30 s idle sleep never
                # delays the first check past the 35 s trust window.
                self.wake.wait(CHECK_SECONDS if self.config.get('enabled') else IDLE_CHECK_SECONDS)
                self.wake.clear()

        threading.Thread(target=loop, daemon=True).start()
