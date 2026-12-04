"""Enter BloomGauge with a controlled import path and bundled CA trust roots."""

import logging
import os
from pathlib import Path
import runpy
import sys

root = Path(__file__).resolve().parent
sys.path.insert(0, str(root))
os.environ['SSL_CERT_FILE'] = str(root / 'push_vendor/certifi/cacert.pem')


def log_failed_start():
    """The app discards the collector's stderr. A start that fails before the collector has set
    up its log (a module missing from the bundle, say) goes to bloom.log here, next to the
    history (--data), so a problem report can include it."""
    try:
        data = Path(sys.argv[sys.argv.index('--data') + 1])
        folder = data.parent / 'logs'
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        handler = logging.FileHandler(folder / 'bloom.log', encoding='utf-8')
    except (ValueError, IndexError, OSError):
        return
    handler.setFormatter(logging.Formatter('%(asctime)s %(levelname)s %(name)s: %(message)s'))
    log = logging.getLogger('bloom.startup')
    log.propagate = False
    log.addHandler(handler)
    log.exception("BloomGauge's collector could not start.")
    handler.close()


try:
    runpy.run_path(str(root / 'collector.py'), run_name='__main__')
except Exception:
    # Once the collector has set up its log, it writes its own failures there.
    if not getattr(logging.getLogger('bloom'), '_bloom_configured', False):
        log_failed_start()
    raise
