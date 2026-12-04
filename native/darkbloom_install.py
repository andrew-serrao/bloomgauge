"""Darkbloom's verified install, done natively (SPEC-DARKBLOOM-SETUP §3, Andrew's Option B).

BloomGauge never runs Darkbloom's install script. After the user's one consent it does the
same verified steps itself, as the user, with no sudo:

1. GET https://api.darkbloom.dev/v1/releases/latest (HTTPS only, redirects stay on https).
   `url` (https), `bundle_hash`, `binary_hash`, `metallib_hash` and `version` are required.
2. Download the tarball to ~/.darkbloom/.bloomgauge-staging-<uuid>/bundle.tar.gz.
3. Check its SHA-256 against `bundle_hash` (while downloading and again from disk).
4. Extract into staging (member names, types and link targets checked first). Require
   Darkbloom.app, flat bin/{darkbloom,darkbloom-enclave,mlx.metallib} and the app's own
   Contents/MacOS copies; check `binary_hash` and `metallib_hash`, both flat and in the app.
   Required, a paged release: the paged-kernel-v1 capability ("1"), engine_v2_kv_backend in
   the executable, exactly one non-empty pagedattention.metal in the MLXLMCommon bundle. The
   fan helper set (Contents/Helpers/darkbloom-fan-helper at 0755, the fan-helper-v1
   capability, darkbloom-fan-helper-v1 in the executable) is all there or all absent.
5. `codesign --verify --deep --strict` against the pinned requirement (identifier
   io.darkbloom.provider, leaf OU SLDQ2GJ6TL); the fan helper against its own
   (io.darkbloom.fan-helper, same team).
6. `spctl --assess --type execute`: "accepted", from a notarized Developer ID.
7. `Darkbloom.app/Contents/MacOS/darkbloom runtime-smoke` with the script's environment
   (SMOKE_ENV); with app-attest-callback-v1, its output must include
   "app-attest-callback-runtime-smoke: ok".
8. Swap into place: back up anything in the way, rename the staged app in, make
   ~/.darkbloom/bin/{darkbloom,darkbloom-enclave,mlx.metallib} relative links to
   ../Darkbloom.app/Contents/MacOS/*; any failure restores the backup. The installed app is
   verified again in place.
9. `darkbloom-enclave info` (the Secure Enclave key).

Every check fails closed with InstallFailed(code). None of them can be skipped: there is no
flag, argument or setting that turns one off. The caller says so in plain words (FALLBACK; never
a Terminal command) and offers Try again and a Send report button.

This is the only code in BloomGauge that writes inside ~/.darkbloom, and only there: its own
`.bloomgauge-staging-*` folders (removed when done, or after a day) plus the swap of
`Darkbloom.app` and the three `bin/` links. It never edits ~/.zshrc, never touches
/usr/local/bin and never installs a device-management profile.
"""

import hashlib
import json
import os
import pathlib
import re
import shutil
import stat
import subprocess
import tarfile
import time
import urllib.error
import urllib.request
import uuid
from urllib.parse import urlsplit

RELEASE_URL = 'https://api.darkbloom.dev/v1/releases/latest'
# For a Darkbloom build BloomGauge leaves alone (a developer build): its users are developers.
INSTALL_ELSEWHERE = 'Install Darkbloom from darkbloom.dev, then reopen BloomGauge.'
# BloomGauge installs Darkbloom itself; darkbloom.dev offers only a Terminal installer, so a failed
# install says to try again or report it (Getting ready shows both buttons).
FALLBACK = (
    'BloomGauge couldn’t finish installing Darkbloom. Press Try again. If it keeps failing, press '
    'Send report.'
)
TEAM = 'SLDQ2GJ6TL'  # Eigen Labs, Inc. (Apple Developer ID team)
PROVIDER_ID = 'io.darkbloom.provider'
FAN_HELPER_ID = 'io.darkbloom.fan-helper'
USER_AGENT = 'BloomGauge-setup/1'


def requirement(identifier):
    """The pinned code-signing requirement: Apple-anchored, this identifier, Eigen Labs' team."""
    return (
        'anchor apple generic and identifier "%s" and certificate leaf[subject.OU] = "%s"'
        % (identifier, TEAM)
    )


REQUIREMENT = requirement(PROVIDER_ID)
STAGING_PREFIX = '.bloomgauge-staging-'
STAGING_NAME = re.compile(r'\.bloomgauge-staging-[0-9a-f]{32}')
STAGING_MAX_AGE = 86400  # older staging folders are removed on the next launch (§8)
HASH = re.compile(r'[0-9a-f]{64}')
VERSION = re.compile(r'\d{1,4}\.\d{1,4}\.\d{1,6}(?:[-+.][0-9A-Za-z.-]{1,32})?')
RELEASE_BYTES = 64 * 1024
BUNDLE_MAX_BYTES = 2 * 1024**3
EXTRACT_MAX_BYTES = 8 * 1024**3
MAX_MEMBERS = 50000
CHUNK = 1024 * 1024
READ_TIMEOUT = 30
CHECK_SECONDS = 180  # codesign --deep / spctl on a large bundle
SMOKE_SECONDS = 300
ENCLAVE_SECONDS = 60
# The bundle's layout, as install.sh checks it (Darkbloom master 6af40ccb, via BK Onboarding,
# Sep 30): the tarball root holds flat bin/{darkbloom,darkbloom-enclave,mlx.metallib} and
# Darkbloom.app, whose Contents/MacOS holds the same three. ~/.darkbloom/bin/<name> are
# relative links to ../Darkbloom.app/Contents/MacOS/<name>.
LINKS = ('darkbloom', 'darkbloom-enclave', 'mlx.metallib')
APP = 'Darkbloom.app'
APP_BINARY = 'Contents/MacOS/darkbloom'
IN_APP = {name: 'Contents/MacOS/' + name for name in LINKS}
LINK_TARGET = {name: '../' + APP + '/' + IN_APP[name] for name in LINKS}
CAPABILITIES = 'Contents/Resources/darkbloom-runtime-capabilities'
PAGED_KERNEL = CAPABILITIES + '/paged-kernel-v1'  # required, content "1"
FAN_CAPABILITY = CAPABILITIES + '/fan-helper-v1'  # required with a fan helper, content "1"
ATTEST_CAPABILITY = CAPABILITIES + '/app-attest-callback-v1'  # optional
MLX_BUNDLE = 'Contents/Resources/mlx-swift-lm_MLXLMCommon.bundle'
PAGED_METAL = 'pagedattention.metal'  # exactly one in MLX_BUNDLE
FAN_HELPER = 'Contents/Helpers/darkbloom-fan-helper'  # optional; mode 0755, its own pin
# The fan helper is a set: this code marker in Darkbloom's executable, the fan-helper-v1
# capability and the helper itself, all present or all absent.
FAN_CODE_MARKER = b'darkbloom-fan-helper-v1'
# A paged release: Darkbloom's executable carries this (install.sh refuses pre-paged releases).
PAGED_CODE_MARKER = b'engine_v2_kv_backend'
ATTEST_SMOKE_LINE = 'app-attest-callback-runtime-smoke: ok'
# runtime-smoke runs with the script's environment.
SMOKE_ENV = {
    'DARKBLOOM_NO_UPDATE_CHECK': '1',
    'DARKBLOOM_GEMMA4_PREFILL_CHUNK_EVAL': '18',
    'MLX_GEMMA4_FUSED_WEIGHTED_UNSORT': '1',
    'MLX_GATHER_QMM_EXPERT_SLICES': '1',
}

# Failure codes (short, fixed, safe for a problem report).
CODES = (
    'release',  # the release JSON is missing a field, not https, or not for this Mac
    'new-release',  # a newer release than the one the user agreed to: agree again
    'download',
    'disk',
    'hash',
    'archive',  # an unsafe or unreadable tarball
    'layout',  # the bundle layout isn't the expected one
    'binary-hash',
    'metallib-hash',
    'signature',
    'fan-helper',
    'gatekeeper',
    'smoke',
    'changed',  # something appeared in ~/.darkbloom meanwhile: left alone
    'swap',
    'enclave',
    'cancelled',
)
# Codes after which the official command is offered (a verification failed or can't finish).
FALLBACK_CODES = frozenset(CODES) - {'new-release', 'cancelled', 'disk', 'enclave'}


class InstallFailed(Exception):
    def __init__(self, code, detail=''):
        super().__init__(detail or code)
        self.code = code if code in CODES else 'release'
        self.detail = detail


# ---- paths --------------------------------------------------------------------------------


def home_ok(home):
    """A real, absolute home folder: never empty, never '/', never relative."""
    if not isinstance(home, pathlib.Path):
        return False
    text = str(home)
    return bool(text) and home.is_absolute() and len(home.parts) >= 3 and '\x00' not in text


def darkbloom_dir(home):
    if not home_ok(home):
        raise InstallFailed('changed', 'The home folder could not be verified.')
    return home / '.darkbloom'


def staging_ok(home, path):
    """`path` is one of BloomGauge's own staging folders: directly in ~/.darkbloom, named
    .bloomgauge-staging-<32 hex>, a real directory (not a link). Guarded against empty paths."""
    if not home_ok(home) or not isinstance(path, pathlib.Path) or not path.is_absolute():
        return False
    parent = home / '.darkbloom'
    return (
        str(path.parent) == str(parent)
        and STAGING_NAME.fullmatch(path.name) is not None
        and not os.path.islink(str(parent))
        and not os.path.islink(str(path))
        and os.path.isdir(str(path))
    )


def remove_staging(home, path):
    """Remove one of BloomGauge's staging folders. Anything else is refused."""
    if not staging_ok(home, path):
        return False
    root = os.path.realpath(str(path))

    def writable(function, name, info):
        # A read-only folder unpacked from the download: make it writable, inside staging only.
        parent = os.path.dirname(name)
        if os.path.realpath(parent) == root or os.path.realpath(parent).startswith(root + os.sep):
            os.chmod(parent, 0o700)
            function(name)
        else:
            raise info[1]

    shutil.rmtree(str(path), onerror=writable)
    return True


def cleanup_staging(home, now=None, max_age=STAGING_MAX_AGE):
    """Staging folders older than `max_age` (§8); a younger one may belong to a running install.
    Returns how many were removed."""
    now = time.time() if now is None else now
    try:
        base = darkbloom_dir(home)
    except InstallFailed:
        return 0
    if os.path.islink(str(base)) or not base.is_dir():
        return 0
    removed = 0
    with os.scandir(str(base)) as entries:
        old = []
        for entry in entries:
            if not STAGING_NAME.fullmatch(entry.name):
                continue
            try:
                info = entry.stat(follow_symlinks=False)
            except OSError:
                continue
            if stat.S_ISDIR(info.st_mode) and 0 <= max_age < now - info.st_mtime:
                old.append(entry.name)
    for name in old:
        try:
            removed += bool(remove_staging(home, base / name))
        except OSError:
            continue
    return removed


def make_staging(home):
    base = darkbloom_dir(home)
    if os.path.islink(str(base)):
        raise InstallFailed('changed', '~/.darkbloom is a link; BloomGauge leaves it alone.')
    if not base.exists():
        os.mkdir(str(base), 0o755)  # as Darkbloom's own installer makes it
    if not base.is_dir():
        raise InstallFailed('changed', '~/.darkbloom is not a folder.')
    path = base / (STAGING_PREFIX + uuid.uuid4().hex)
    os.mkdir(str(path), 0o700)
    return path


# ---- release and download -----------------------------------------------------------------


def https_url(value):
    if not isinstance(value, str) or not value or len(value) > 2048:
        return False
    if any(c.isspace() or ord(c) < 32 for c in value):
        return False
    parts = urlsplit(value)
    return parts.scheme == 'https' and bool(parts.hostname) and '@' not in parts.netloc


def parse_release(data):
    """The release JSON's required fields, validated, or InstallFailed('release')."""
    if not isinstance(data, dict):
        raise InstallFailed('release', 'Darkbloom’s release information could not be read.')
    missing = [
        k
        for k in ('url', 'bundle_hash', 'binary_hash', 'metallib_hash', 'version')
        if not isinstance(data.get(k), str) or not data.get(k)
    ]
    if missing:
        raise InstallFailed('release', 'The release information is missing ' + ', '.join(missing))
    if not https_url(data['url']):
        raise InstallFailed('release', 'The release download is not an https address.')
    hashes = {k: data[k].strip().lower() for k in ('bundle_hash', 'binary_hash', 'metallib_hash')}
    if not all(HASH.fullmatch(v) for v in hashes.values()):
        raise InstallFailed('release', 'The release hashes are not SHA-256 values.')
    if not VERSION.fullmatch(data['version']):
        raise InstallFailed('release', 'The release version could not be read.')
    if data.get('platform') not in (None, 'macos-arm64') or data.get('active') is False:
        raise InstallFailed('release', 'The latest release is not for this Mac.')
    return {
        'version': data['version'],
        'url': data['url'],
        'bundleHash': hashes['bundle_hash'],
        'binaryHash': hashes['binary_hash'],
        'metallibHash': hashes['metallib_hash'],
    }


class HttpsOnlyRedirect(urllib.request.HTTPRedirectHandler):
    """Follows a redirect only to another https address."""

    max_redirections = 5

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not https_url(newurl):
            raise urllib.error.HTTPError(newurl, code, 'Redirect off https refused', headers, fp)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def open_url(url, timeout=READ_TIMEOUT):
    """The real opener: https only, redirects only to https."""
    if not https_url(url):
        raise InstallFailed('release', 'Only https addresses are used.')
    opener = urllib.request.build_opener(HttpsOnlyRedirect)
    return opener.open(
        urllib.request.Request(url, headers={'User-Agent': USER_AGENT}), timeout=timeout
    )


def final_url(response, url):
    getter = getattr(response, 'geturl', None)
    return getter() if callable(getter) else url


def fetch_release(opener=open_url):
    """Step 1: the latest release, over https only."""
    try:
        with opener(RELEASE_URL, timeout=READ_TIMEOUT) as response:
            if not https_url(final_url(response, RELEASE_URL)):
                raise InstallFailed('release', 'The release information came from off https.')
            raw = response.read(RELEASE_BYTES + 1)
    except InstallFailed:
        raise
    except Exception:
        raise InstallFailed('release', 'Darkbloom’s release information could not be fetched.')
    if len(raw) > RELEASE_BYTES:
        raise InstallFailed('release', 'The release information is too large.')
    try:
        data = json.loads(raw)
    except ValueError:
        raise InstallFailed('release', 'Darkbloom’s release information could not be read.')
    return parse_release(data)


def download(opener, url, dest, progress=None, cancel=None, limit=BUNDLE_MAX_BYTES):
    """Step 2: stream `url` into a new file `dest` (never an existing file or a link). Returns
    (sha256 hex, bytes, seconds)."""
    if not https_url(url):
        raise InstallFailed('release', 'The release download is not an https address.')
    started = time.monotonic()
    digest = hashlib.sha256()
    count = 0
    try:
        with opener(url, timeout=READ_TIMEOUT) as response:
            if not https_url(final_url(response, url)):
                raise InstallFailed('download', 'The download was redirected off https.')
            length = None
            headers = getattr(response, 'headers', None)
            text = headers.get('Content-Length') if headers is not None else None
            if text is not None:
                try:
                    length = int(text)
                except ValueError:
                    raise InstallFailed('download', 'The download size could not be read.')
                if not 0 < length <= limit:
                    raise InstallFailed('download', 'The download is larger than expected.')
            fd = os.open(
                str(dest), os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_NOFOLLOW', 0), 0o600
            )
            with os.fdopen(fd, 'wb') as out:
                while True:
                    if cancel is not None and cancel.is_set():
                        raise InstallFailed('cancelled', 'Setup was stopped.')
                    chunk = response.read(CHUNK)
                    if not chunk:
                        break
                    count += len(chunk)
                    if count > limit:
                        raise InstallFailed('download', 'The download is larger than expected.')
                    digest.update(chunk)
                    out.write(chunk)
                    if progress:
                        progress(count, length)
            if length is not None and count != length:
                raise InstallFailed('download', 'The download stopped before it finished.')
    except InstallFailed:
        raise
    except OSError as error:
        if getattr(error, 'errno', None) == 28:  # ENOSPC
            raise InstallFailed('disk', 'There is not enough free disk space.')
        raise InstallFailed('download', 'Darkbloom’s download could not be completed.')
    except Exception:
        raise InstallFailed('download', 'Darkbloom’s download could not be completed.')
    return digest.hexdigest(), count, time.monotonic() - started


def sha256_file(path):
    digest = hashlib.sha256()
    fd = os.open(str(path), os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0))
    with os.fdopen(fd, 'rb') as handle:
        for chunk in iter(lambda: handle.read(CHUNK), b''):
            digest.update(chunk)
    return digest.hexdigest()


# ---- the archive --------------------------------------------------------------------------


def _clean(name):
    while name.startswith('./'):
        name = name[2:]
    return name.rstrip('/')


ROOT_ENTRIES = ('.', './')  # the bundle's own root: Darkbloom tars with `-C dir .` (0.9.14)


def member_problem(member):
    """Why a tar member is unsafe to extract, or None. The bundle's root directory entry ("." or
    "./", Darkbloom's tarballs start with it) is fine; a "." that isn't a directory, or a "." or
    ".." anywhere inside a path, is still refused."""
    if member.name in ROOT_ENTRIES and member.isdir():
        return None
    name = _clean(member.name)
    if not name or name.startswith('/') or any(ord(c) < 32 for c in name):
        return 'name'
    parts = name.split('/')
    if any(p in ('', '.', '..') for p in parts):
        return 'name'
    if not (member.isdir() or member.isreg() or member.issym()):
        return 'type'  # hard links, devices, fifos
    if member.mode & (stat.S_ISUID | stat.S_ISGID):
        return 'mode'
    if member.issym():
        link = member.linkname
        if not link or link.startswith('/') or any(ord(c) < 32 for c in link):
            return 'link'
        target = os.path.normpath(os.path.join(os.path.dirname(name), link))
        if target == '..' or target.startswith('../') or target.startswith('/'):
            return 'link'
    return None


def check_archive(path):
    """Every member is safe to extract (step 4, before extraction). Returns the top-level names."""
    top, total, count = set(), 0, 0
    try:
        with tarfile.open(str(path), 'r:gz') as archive:
            for member in archive:
                count += 1
                total += max(0, member.size)
                if count > MAX_MEMBERS or total > EXTRACT_MAX_BYTES:
                    raise InstallFailed('archive', 'The download unpacks larger than expected.')
                problem = member_problem(member)
                if problem:
                    raise InstallFailed('archive', 'The download has an unsafe entry (%s).' % problem)
                if member.name not in ROOT_ENTRIES:
                    top.add(_clean(member.name).split('/')[0])
    except InstallFailed:
        raise
    except (tarfile.TarError, OSError, EOFError, ValueError):
        raise InstallFailed('archive', 'The download could not be unpacked.')
    if count == 0:
        raise InstallFailed('archive', 'The download is empty.')
    return top


def check_tree(root):
    """After extraction: no link leads outside `root`, nothing is setuid, nothing unexpected."""
    real = os.path.realpath(str(root))
    for directory, dirs, files in os.walk(str(root), followlinks=False):
        for name in dirs + files:
            path = os.path.join(directory, name)
            info = os.lstat(path)
            if stat.S_ISLNK(info.st_mode):
                target = os.path.realpath(path)
                if target != real and not target.startswith(real + os.sep):
                    raise InstallFailed('archive', 'The download links outside its folder.')
            elif stat.S_ISREG(info.st_mode):
                if info.st_mode & (stat.S_ISUID | stat.S_ISGID):
                    raise InstallFailed('archive', 'The download has a setuid file.')
            elif not stat.S_ISDIR(info.st_mode):
                raise InstallFailed('archive', 'The download has an unexpected file type.')


def extract(runner, archive, dest):
    """Step 4: macOS's own tar (as the script uses it: it restores a bundle's extended
    attributes from AppleDouble entries), after check_archive; bsdtar also refuses absolute
    paths, '..' and writing through links by default."""
    check_archive(archive)
    os.mkdir(str(dest), 0o700)
    try:
        result = runner(
            ['/usr/bin/tar', '-x', '-z', '-f', str(archive), '-C', str(dest)],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=600,
            check=False,
            env=child_env(),
        )
    except (OSError, subprocess.SubprocessError):
        raise InstallFailed('archive', 'The download could not be unpacked.')
    if result.returncode != 0:
        raise InstallFailed('archive', 'The download could not be unpacked.')
    check_tree(dest)


def regular(path):
    try:
        return stat.S_ISREG(os.lstat(str(path)).st_mode)
    except OSError:
        return False


def marker_one(path):
    """A capability marker: a regular file whose content is "1" (a final newline allowed)."""
    if not regular(path):
        return False
    try:
        with open(str(path), 'rb') as handle:
            return handle.read(8) in (b'1', b'1\n')
    except OSError:
        return False


def contains(path, marker, chunk=CHUNK):
    """`marker` occurs in the file (read in overlapping chunks)."""
    tail = b''
    try:
        with open(str(path), 'rb') as handle:
            for block in iter(lambda: handle.read(chunk), b''):
                if marker in tail + block:
                    return True
                tail = block[-len(marker) :]
    except OSError:
        return False
    return False


def check_layout(root, release):
    """Step 4: the files install.sh requires, and the release's hashes both flat and inside
    the app. Returns the app path and its optional features ({'fanHelper', 'attestCallback'})."""
    app = root / APP
    if os.path.islink(str(app)) or not app.is_dir():
        raise InstallFailed('layout', 'The download has no Darkbloom.app.')
    for name in LINKS:
        if not regular(root / 'bin' / name):
            raise InstallFailed('layout', 'The download has no bin/%s.' % name)
        if not regular(app / IN_APP[name]):
            raise InstallFailed('layout', 'The app has no Contents/MacOS/%s.' % name)
    if sha256_file(root / 'bin/darkbloom') != release['binaryHash']:
        raise InstallFailed('binary-hash', 'bin/darkbloom does not match the release.')
    if sha256_file(app / APP_BINARY) != release['binaryHash']:
        raise InstallFailed('binary-hash', 'The app’s darkbloom does not match the release.')
    if sha256_file(root / 'bin/mlx.metallib') != release['metallibHash']:
        raise InstallFailed('metallib-hash', 'bin/mlx.metallib does not match the release.')
    if sha256_file(app / IN_APP['mlx.metallib']) != release['metallibHash']:
        raise InstallFailed('metallib-hash', 'The app’s mlx.metallib does not match the release.')
    # A paged release, as install.sh requires.
    if not marker_one(app / PAGED_KERNEL):
        raise InstallFailed('layout', 'The app has no paged-kernel-v1 capability.')
    if not contains(app / APP_BINARY, PAGED_CODE_MARKER):
        raise InstallFailed('layout', 'Darkbloom’s executable is not a paged release.')
    bundle = app / MLX_BUNDLE
    metal = [
        os.path.join(d, f)
        for d, _, files in os.walk(str(bundle), followlinks=False)
        for f in files
        if f == PAGED_METAL
    ]
    if (
        os.path.islink(str(bundle))
        or not bundle.is_dir()
        or len(metal) != 1
        or not regular(metal[0])
        or os.lstat(metal[0]).st_size == 0
    ):
        raise InstallFailed('layout', 'The app does not have exactly one pagedattention.metal.')
    # The fan helper set: all three or none.
    helper = app / FAN_HELPER
    parts = (
        os.path.lexists(str(helper)),
        os.path.lexists(str(app / FAN_CAPABILITY)),
        contains(app / APP_BINARY, FAN_CODE_MARKER),
    )
    fan = all(parts)
    if any(parts) and not fan:
        raise InstallFailed('fan-helper', 'Darkbloom’s fan helper is only partly there.')
    if fan and (
        not regular(helper)
        or stat.S_IMODE(os.lstat(str(helper)).st_mode) != 0o755
        or not marker_one(app / FAN_CAPABILITY)
    ):
        raise InstallFailed('fan-helper', 'Darkbloom’s fan helper is not as expected.')
    return app, {
        'fanHelper': fan,
        'attestCallback': os.path.lexists(str(app / ATTEST_CAPABILITY)),
    }


# ---- signatures, Gatekeeper, smoke test ---------------------------------------------------


def child_env(extra=None):
    """The environment for every command BloomGauge runs here, without its own per-launch
    secrets (BLOOM_SESSION_TOKEN, BLOOM_NATIVE_TOKEN and the like)."""
    env = {k: v for k, v in os.environ.items() if not k.startswith('BLOOM_')}
    env.update(extra or {})
    return env


def _run(runner, argv, timeout, env=None):
    return runner(
        [str(a) for a in argv],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
        env=child_env(env),
    )


def signed_by_pin(runner, path, identifier=PROVIDER_ID):
    """codesign --verify --deep --strict against the pinned requirement. True/False; None when
    codesign could not run."""
    try:
        result = _run(
            runner,
            [
                '/usr/bin/codesign',
                '--verify',
                '--deep',
                '--strict',
                '-R=' + requirement(identifier),
                str(path),
            ],
            CHECK_SECONDS,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return result.returncode == 0


def verify_signature(runner, app, features=None):
    """Step 5: the app, then the fan helper (when there is one) against its own pin."""
    if signed_by_pin(runner, app) is not True:
        raise InstallFailed(
            'signature', 'Darkbloom.app is not signed by Eigen Labs (team %s).' % TEAM
        )
    fan = (features or {}).get('fanHelper') or os.path.lexists(str(app / FAN_HELPER))
    if fan and signed_by_pin(runner, app / FAN_HELPER, FAN_HELPER_ID) is not True:
        raise InstallFailed('fan-helper', 'Darkbloom’s fan helper is not signed as expected.')


def assess(runner, app):
    """Step 6: Gatekeeper accepts it as notarized Developer ID code. With Gatekeeper turned
    off, spctl says "accepted" with an override and no source: that is refused."""
    try:
        result = _run(
            runner, ['/usr/sbin/spctl', '--assess', '--type', 'execute', '-v', str(app)], CHECK_SECONDS
        )
    except (OSError, subprocess.SubprocessError):
        raise InstallFailed('gatekeeper', 'Gatekeeper could not check Darkbloom.app.')
    text = '%s\n%s' % (result.stdout or '', result.stderr or '')
    if (
        result.returncode != 0
        or not re.search(r':\s*accepted\s*$', text, re.M)
        or 'source=Notarized Developer ID' not in text
        or 'override=' in text
    ):
        raise InstallFailed('gatekeeper', 'Gatekeeper did not accept Darkbloom.app as notarized.')


def smoke(runner, app, features=None):
    """Step 7: the same runtime smoke test the official script runs, with its environment.
    With the app-attest-callback-v1 capability, its output must say the callback works."""
    try:
        result = _run(runner, [app / APP_BINARY, 'runtime-smoke'], SMOKE_SECONDS, env=SMOKE_ENV)
    except (OSError, subprocess.SubprocessError):
        raise InstallFailed('smoke', 'Darkbloom’s runtime smoke test did not finish.')
    if result.returncode != 0:
        raise InstallFailed('smoke', 'Darkbloom’s runtime smoke test failed.')
    attest = (features or {}).get('attestCallback') or os.path.lexists(str(app / ATTEST_CAPABILITY))
    lines = ('%s\n%s' % (result.stdout or '', result.stderr or '')).splitlines()
    if attest and ATTEST_SMOKE_LINE not in (line.strip() for line in lines):
        raise InstallFailed('smoke', 'Darkbloom’s App Attest callback smoke test did not pass.')


# ---- the swap -----------------------------------------------------------------------------


def ours_link(home, link):
    """A bin/ link that points into ~/.darkbloom/Darkbloom.app (whether that exists or not)."""
    if not os.path.islink(str(link)):
        return False
    target = os.readlink(str(link))
    if not os.path.isabs(target):
        target = os.path.join(os.path.dirname(str(link)), target)
    app = str(home / '.darkbloom' / APP)
    target = os.path.normpath(target)
    return target == app or target.startswith(app + os.sep)


def dangling_ours(home, link):
    """A leftover bin/ link from an earlier install: into ~/.darkbloom/Darkbloom.app, whose
    target is gone. The only kind of entry the swap replaces."""
    return ours_link(home, link) and not os.path.exists(str(link))


def swap(home, staged_app, backup, allow_replace=False):
    """Step 8: move the staged app into place and point the bin/ links at it. Anything in the
    way is moved to `backup` first; any failure puts everything back as it was. An existing
    app is replaced only with `allow_replace` (setup never passes it: an installed Darkbloom
    is always left alone, §10). Returns the undo log (for restore)."""
    base = darkbloom_dir(home)
    dest = base / APP
    bin_dir = base / 'bin'
    if str(backup.parent) != str(base) and str(backup.parent.parent) != str(base):
        raise InstallFailed('swap', 'The backup folder is not in ~/.darkbloom.')
    # Everything is checked before anything moves.
    if os.path.lexists(str(dest)) and not allow_replace:
        raise InstallFailed('changed', 'Darkbloom.app appeared meanwhile; left alone.')
    if os.path.islink(str(bin_dir)) or (os.path.lexists(str(bin_dir)) and not bin_dir.is_dir()):
        raise InstallFailed('changed', '~/.darkbloom/bin is not a folder.')
    for name in LINKS:
        link = bin_dir / name
        if os.path.lexists(str(link)) and not dangling_ours(home, link):
            raise InstallFailed('changed', '~/.darkbloom/bin/%s is in use; left alone.' % name)
    done = []  # undo log, newest last
    temps = []

    def backup_dir():
        if not os.path.isdir(str(backup)):
            os.mkdir(str(backup), 0o700)
            done.append(('backup-made', None))
        return backup

    try:
        if os.path.lexists(str(dest)):
            os.rename(str(dest), str(backup_dir() / APP))
            done.append(('app-backup', None))
        os.rename(str(staged_app), str(dest))
        done.append(('app-in', None))
        if not os.path.lexists(str(bin_dir)):
            os.mkdir(str(bin_dir), 0o755)
            done.append(('bin-made', None))
        for name in LINKS:
            link = bin_dir / name
            temp = bin_dir / ('.%s.bloomgauge-%s' % (name, uuid.uuid4().hex))
            os.symlink(LINK_TARGET[name], str(temp))  # ../Darkbloom.app/Contents/MacOS/<name>
            temps.append(temp)
            if os.path.lexists(str(link)):
                # Checked dangling above; with the new app in place it may resolve now.
                if not ours_link(home, link):
                    raise InstallFailed('changed', '~/.darkbloom/bin/%s changed meanwhile.' % name)
                os.rename(str(link), str(backup_dir() / ('bin-' + name)))
                done.append(('link-backup', name))
            os.rename(str(temp), str(link))
            temps.remove(temp)
            done.append(('link-in', name))
    except Exception as error:
        restore(home, staged_app, backup, done, temps)
        if isinstance(error, InstallFailed):
            raise
        raise InstallFailed('swap', 'Darkbloom could not be moved into place; nothing changed.')
    return done


def restore(home, staged_app, backup, done, temps=()):
    """Undo a swap, newest step first. Only BloomGauge's own links are unlinked."""
    base = home / '.darkbloom'
    for temp in temps:
        try:
            if os.path.islink(str(temp)):
                os.unlink(str(temp))
        except OSError:
            pass
    for kind, name in reversed(done):
        try:
            if kind == 'link-in':
                link = base / 'bin' / name
                if os.path.islink(str(link)):
                    os.unlink(str(link))
            elif kind == 'link-backup':
                os.rename(str(backup / ('bin-' + name)), str(base / 'bin' / name))
            elif kind == 'bin-made':
                os.rmdir(str(base / 'bin'))  # only if still empty
            elif kind == 'backup-made':
                os.rmdir(str(backup))  # only if still empty
            elif kind == 'app-in':
                os.rename(str(base / APP), str(staged_app))
            elif kind == 'app-backup':
                os.rename(str(backup / APP), str(base / APP))
        except OSError:
            continue


def unlinked(runner, home):
    """An app in place that passes the pin while none of the bin/ links exists yet: an install
    interrupted between its two renames (a crash or power loss). relink() finishes it."""
    base = home / '.darkbloom'
    app = base / APP
    if os.path.islink(str(app)) or not app.is_dir() or os.path.islink(str(base / 'bin')):
        return False
    if any(os.path.lexists(str(base / 'bin' / name)) for name in LINKS):
        return False
    return signed_by_pin(runner, app) is True


def relink(home, runner):
    """Finish an interrupted swap: point the missing bin/ links at the app in place, which
    passes the pin (its sealed contents are what the links lead to). Raises InstallFailed."""
    base = darkbloom_dir(home)
    app = base / APP
    if not unlinked(runner, home):
        raise InstallFailed('changed', 'Darkbloom changed meanwhile; left alone.')
    for name in LINKS:
        if not regular(app / IN_APP[name]):
            raise InstallFailed('layout', 'The app has no Contents/MacOS/%s.' % name)
    bin_dir = base / 'bin'
    made = []
    try:
        if not bin_dir.exists():
            os.mkdir(str(bin_dir), 0o755)
        for name in LINKS:
            temp = bin_dir / ('.%s.bloomgauge-%s' % (name, uuid.uuid4().hex))
            os.symlink(LINK_TARGET[name], str(temp))
            made.append(temp)
            if os.path.lexists(str(bin_dir / name)):
                raise InstallFailed('changed', '~/.darkbloom/bin/%s appeared meanwhile.' % name)
            os.rename(str(temp), str(bin_dir / name))
            made[-1] = bin_dir / name
    except Exception as error:
        for link in made:
            if os.path.islink(str(link)):
                os.unlink(str(link))
        if isinstance(error, InstallFailed):
            raise
        raise InstallFailed('swap', 'Darkbloom’s links could not be made.')
    if not installed_ok(runner, home):
        raise InstallFailed('signature', 'The installed Darkbloom.app did not verify.')


def installed_ok(runner, home):
    """The app in place passes the pin and every bin/ link leads into it."""
    base = home / '.darkbloom'
    app = base / APP
    if os.path.islink(str(app)) or not app.is_dir():
        return False
    real = os.path.realpath(str(app))
    for name in LINKS:
        target = os.path.realpath(str(base / 'bin' / name))
        if not target.startswith(real + os.sep) or not regular(target):
            return False
    return signed_by_pin(runner, app) is True


def enclave_info(runner, home):
    """Step 9: Darkbloom sets up its Secure Enclave key. True when it succeeded."""
    try:
        result = _run(
            runner, [home / '.darkbloom/bin/darkbloom-enclave', 'info'], ENCLAVE_SECONDS
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return result.returncode == 0


# ---- the whole install --------------------------------------------------------------------


def install(home, runner, consented, opener=open_url, progress=None, cancel=None):
    """Steps 1-9 for the release the user agreed to (`consented`: its bundle SHA-256). Returns
    {'version', 'bytes', 'seconds', 'enclave'}; raises InstallFailed. The staging folder is
    removed whatever happens."""
    note = progress or (lambda *a, **k: None)

    def stopped():
        if cancel is not None and cancel.is_set():
            raise InstallFailed('cancelled', 'Setup was stopped.')

    note('release')
    release = fetch_release(opener)
    if release['bundleHash'] != consented:
        raise InstallFailed(
            'new-release',
            'Darkbloom %s came out after you agreed. Review the new version and agree again.'
            % release['version'],
        )
    base = darkbloom_dir(home)
    if os.path.lexists(str(base / APP)):
        raise InstallFailed('changed', 'Darkbloom.app is already there; BloomGauge leaves it alone.')
    staging = make_staging(home)
    try:
        archive = staging / 'bundle.tar.gz'
        note('download', 0, None)
        digest, count, seconds = download(
            opener,
            release['url'],
            archive,
            progress=lambda done, total: note('download', done, total),
            cancel=cancel,
        )
        if digest != release['bundleHash'] or sha256_file(archive) != release['bundleHash']:
            raise InstallFailed('hash', 'The download does not match the release’s SHA-256.')
        stopped()
        note('verify')
        root = staging / 'x'
        extract(runner, archive, root)
        app, features = check_layout(root, release)
        stopped()
        verify_signature(runner, app, features)
        stopped()
        assess(runner, app)
        stopped()
        note('smoke')
        smoke(runner, app, features)
        stopped()
        note('swap')
        # The same checks again right before the swap: nothing in staging changed meanwhile.
        check_layout(root, release)
        done = swap(home, app, staging / 'backup')
        if not installed_ok(runner, home):
            restore(home, app, staging / 'backup', done)  # take back what this install placed
            raise InstallFailed('signature', 'The installed Darkbloom.app did not verify.')
        note('enclave')
        enclave = enclave_info(runner, home)
        return {
            'version': release['version'],
            'bytes': count,
            'seconds': seconds,
            'enclave': enclave,
        }
    finally:
        try:
            remove_staging(home, staging)
        except OSError:
            pass
