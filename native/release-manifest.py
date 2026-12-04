"""Allowlisted release metadata and privacy checks (build-time only)."""

import base64, hashlib, json, os, plistlib, re, sys
from pathlib import Path
from personal_data import personal_pattern

try:  # Guardian's offline notices (private builds): their development endpoint never ships.
    from guardian_heartbeat import release_guard
except ImportError:
    release_guard = None
# The only address offline notices (code name: outside alarm) may check in with, as this file's
# own literal: the bundled module's ENDPOINT must equal it (release_guard, Review A B3).
ALARM_ENDPOINT = 'https://bloomformac.com/api/alarm/v1'

# The builder's own home folder and email must never reach a shipped UI asset.
PERSONAL = personal_pattern(Path(__file__).parent)

app = Path(sys.argv[1])
channel = sys.argv[2]
beta = channel == 'beta'
# BLOOM_TEST_BUILD=1 ./native/build-app.sh: a test build, local only (a release can never be
# one). It sends nothing to the website's counters (installation.test_build reads testBuild
# below). Unset, nothing here changes.
test_build = os.environ.get('BLOOM_TEST_BUILD', '')
if test_build not in ('', '1'):
    raise SystemExit('BLOOM_TEST_BUILD must be 1 or unset.')
test_build = test_build == '1'
if test_build and channel != 'local':
    raise SystemExit('A test build (BLOOM_TEST_BUILD=1) is a local build only.')
# Outside builds (open source, Dec 2026): a bundle signed ad hoc (no BLOOM_SIGN_IDENTITY), such
# as a contributor's own build, is marked a test build too, so it sends nothing to the website's
# counters and its pay never reaches the shared pay figures or /earnings. The maintainer's own
# ad-hoc installs set BLOOM_MAINTAINER_BUILD=1 to keep sending as before. Releases are signed with
# a Developer ID, and release_check.py refuses a release whose product-config has the marker.
maintainer = os.environ.get('BLOOM_MAINTAINER_BUILD', '')
if maintainer not in ('', '1'):
    raise SystemExit('BLOOM_MAINTAINER_BUILD must be 1 or unset.')
outside_build = (os.environ.get('BLOOM_SIGN_IDENTITY') or '-') == '-' and maintainer != '1'
resources = app / 'Contents/Resources'
# One app: a personal (local) build and the public build are the same app, so they share the bundle
# id, executable and data folder. Only the channel differs (the public build has the updater and
# the free edition). The public id cannot change: Sparkle will not update an app to a new bundle id.
# The names keep their pre-rename spelling so existing history, settings and updates carry over.
BUNDLE_ID = 'local.bloom.dashboard.beta'
EXECUTABLE = 'BloomDashboardBeta'
DATA_DIRECTORY = 'Bloom Dashboard Beta'
# Include licenses from installed web dependencies, not application/user files.
sections = []
for metadata in sorted(
    (Path(__file__).resolve().parent.parent / 'node_modules/.pnpm').glob(
        '*/node_modules/**/package.json'
    )
):
    try:
        d = json.loads(metadata.read_text())
    except Exception:
        continue
    if not d.get('name') or not d.get('version'):
        continue
    notices = [
        p
        for p in metadata.parent.iterdir()
        if p.is_file()
        and p.name.lower().split('.')[0] in ('license', 'licence', 'copying', 'notice')
    ]
    if notices:
        sections.append(
            d['name']
            + ' '
            + d['version']
            + '\n'
            + '\n'.join(p.read_text(errors='replace') for p in notices)
        )
(resources / 'THIRD_PARTY_WEB.txt').write_text(
    'Web dependency notices (includes build tools)\n\n'
    + '\n\n---\n\n'.join(dict.fromkeys(sections))
)
# The app's name in the menu bar, Dock and About: plain BloomGauge on every channel (Andrew, Oct 10).
# The beta's .app file, disk image and data folder keep their names (BloomDataDirectory, package-beta.sh).
name = 'BloomGauge'
# Personal builds share the current release version so the installed app never looks older.
# Both come from release-notes.json, the one place a release's version is set.
version = json.loads((Path(__file__).parent / 'release-notes.json').read_text())['version']
major, minor, patch = map(int, version.split('.'))
build = str(major * 10000 + minor * 100 + patch)
# The personal edition adds the forecast lab (installation.personal_edition).
product = {'edition': 'free' if beta else 'personal'}
if test_build or outside_build:
    product['testBuild'] = True  # installation.test_build
(resources / 'product-config.json').write_text(json.dumps(product, indent=2) + '\n')
plist = {
    'CFBundleName': name,
    'CFBundleDisplayName': name,
    'CFBundleIdentifier': BUNDLE_ID,
    'CFBundleExecutable': EXECUTABLE,
    'CFBundleIconFile': 'Bloom.icns',
    'CFBundlePackageType': 'APPL',
    'CFBundleShortVersionString': version,
    'CFBundleVersion': build,
    'LSMinimumSystemVersion': '14.0',
    'NSHighResolutionCapable': True,
    'NSAppTransportSecurity': {'NSAllowsLocalNetworking': True},
    'NSHumanReadableCopyright': 'BloomGauge. Includes third-party software; see Third Party Notices.',
    'BloomDataDirectory': DATA_DIRECTORY,
    'BloomReleaseChannel': channel,
}
if beta:
    updates = json.loads((Path(__file__).resolve().parent / 'update-public.json').read_text())
    assert updates['feedURL'] == 'https://bloomformac.com/updates/beta.xml'
    assert len(base64.b64decode(updates['publicEDKey'], validate=True)) == 32
    # Updates are automatic by default (Andrew, Sep 28): Sparkle checks, downloads
    # and installs without a permission prompt, and Updates.swift installs at a
    # quiet moment. A saved choice in the app's user defaults (the off switch in
    # More -> Help & feedback, or an earlier "Don't check") still wins over these.
    plist.update(
        SUFeedURL=updates['feedURL'],
        SUPublicEDKey=updates['publicEDKey'],
        SUEnableAutomaticChecks=True,
        SUAllowsAutomaticUpdates=True,
        SUAutomaticallyUpdate=True,
        SUEnableSystemProfiling=False,
        SUVerifyUpdateBeforeExtraction=True,
        SUEnableJavaScript=False,
        SUScheduledCheckInterval=3600,
    )
(app / 'Contents/Info.plist').write_bytes(plistlib.dumps(plist))
if release_guard is not None and channel != 'local':
    # Beta and release packaging stops if the bundled endpoint isn't ALARM_ENDPOINT or the
    # endpoint override is enabled or reachable. ReleaseGuardError is an AssertionError, raised
    # explicitly (python -O keeps it).
    try:
        release_guard(app, ALARM_ENDPOINT)
    except AssertionError as error:
        raise SystemExit(str(error))
blocked = re.compile(
    '(^|/)(auth_token|daemon-state\\.json|remote-access\\.json|community-insights\\.json|web-push\\.json|usage-reporting\\.json|\\.usage-reporting\\.lock|\\.usage-reporting-[^/]+\\.tmp|outside-alarm\\.json|outside-alarm-endpoint\\.txt|\\.outside-alarm-[^/]+\\.tmp|\\.env|\\.DS_Store)$|\\.(sqlite3?|db|pem|key)(-|$)'
)
files = []
for p in sorted(app.rglob('*')):
    if p.is_symlink():
        if not p.resolve().is_relative_to(app.resolve()):
            raise SystemExit('External link in bundle: ' + str(p.relative_to(app)))
        continue
    if not p.is_file():
        continue
    rel = str(p.relative_to(app))
    if blocked.search(rel) and rel != 'Contents/Resources/push_vendor/certifi/cacert.pem':
        raise SystemExit('Private/runtime file found: ' + rel)
    # CA roots are intentionally bundled; no customer certificate or key is.
    if '/web/' in rel and p.suffix in ('.js', '.html', '.css'):
        body = p.read_text()
        if PERSONAL.search(body):
            raise SystemExit('Personal data found in UI asset')
    files.append(
        {
            'path': rel,
            'bytes': p.stat().st_size,
            'sha256': hashlib.sha256(p.read_bytes()).hexdigest(),
        }
    )
(resources / 'build-manifest.json').write_text(
    json.dumps(
        {'version': version, 'channel': channel, 'hashes': 'before code signing', 'files': files},
        indent=2,
    )
    + '\n'
)
