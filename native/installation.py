"""Per-install id and build edition. Local only; no accounts or licences."""

import json
import logging
import pathlib
import re
import uuid

ROOT = pathlib.Path(__file__).resolve().parent
KEY = 'bloom-installation-v1'
# The hardware the id was made on (optimizer.mac_host(): a hash of the Mac's hardware UUID).
HOST_KEY = 'bloom-installation-host-v1'

log = logging.getLogger('bloom.installation')


def installation_id(history, host='', on_move=None):
    """Random id saved in history. My Macs uses it to tell installs apart.

    `host` is optimizer.mac_host(), '' when it can't be read. The id is saved with the hardware it
    was made on; found on other hardware (a disk image copied to many Macs, or a restore from
    another Mac's backup), it is replaced, so every Mac has its own and My Macs can tell them
    apart. An id saved before the hardware was recorded can't be told, so it is kept and tied to
    this Mac. An unreadable `host` changes nothing. `on_move()` is called when the id was replaced
    for that reason, to forget what else the copy carried (copied_identities.reset)."""
    saved = history.cache(KEY)
    valid = isinstance(saved, str) and re.fullmatch(r'[a-f0-9]{32}', saved) is not None
    made_on = history.cache(HOST_KEY)
    moved = valid and bool(host) and isinstance(made_on, str) and bool(made_on) and made_on != host
    if valid and not moved:
        if host and made_on != host:
            history.cache(HOST_KEY, host)
        return saved
    value = uuid.uuid4().hex
    history.cache(KEY, value)
    history.cache(HOST_KEY, host)  # '' (unknown) is tied to the first hardware read later
    if moved:
        log.info('This install came from another Mac: new install id.')
        if on_move is not None:
            try:
                on_move()
            except Exception:
                log.exception('Forgetting the copied identities failed')
    return value


def personal_edition(config=ROOT / 'product-config.json'):
    """True only in builds made for the maintainer's own Mac (release-manifest.py)."""
    try:
        return json.loads(config.read_text()).get('edition') == 'personal'
    except (OSError, ValueError, AttributeError):
        return False


def test_build(config=ROOT / 'product-config.json'):
    """True only in a test build, which sends nothing to the website's counters: no anonymous
    setup counts (setup_counts.py), no anonymous usage data (feature_counts.py, pay_sharing.py)
    and no optional usage reports or their invitation (usage_integration.py). The one marker is
    the bundle's product-config.json: `testBuild` (BLOOM_TEST_BUILD=1 ./native/build-app.sh,
    local builds only; release-manifest.py), or `setupTest` (the setup test build of the
    onb-testbuild branches, BLOOM_SETUP_TEST=1). Release builds (edition free) and personal
    builds (edition personal) have neither and send as before. A run from source has no config
    (and no app version, so its counts never go out anyway)."""
    try:
        product = json.loads(config.read_text())
        return product.get('testBuild') is True or product.get('setupTest') is True
    except (OSError, ValueError, AttributeError):
        return False
