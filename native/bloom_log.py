"""Backend logging: a small rotating file next to the history database, plus
the most recent warnings in memory for diagnostics.

Background loops must keep running when something fails, but a failure should
leave a trace. Identical messages are logged at most once a minute, so a loop
failing every second can't flood the file. Nothing here records earnings,
account identifiers, tokens or request bodies; callers log fixed messages and
exception types.
"""

import collections
import logging
import logging.handlers
import threading
import time
from pathlib import Path

REPEAT_SECONDS = 60
RECENT = 50
MAX_BYTES = 1024 * 1024
BACKUPS = 3

recent = collections.deque(maxlen=RECENT)
# Silent until setup() runs (tests, tools): no fallback printing to stderr.
logging.getLogger('bloom').addHandler(logging.NullHandler())
_lock = threading.Lock()
# Errors noted before setup() (left_out: modules are imported before the app configures
# logging), written by setup() once it has. (logger, message, exception)
_early = []
_early_lock = threading.Lock()


class _Repeats(logging.Filter):
    """Drop a message identical to one this handler wrote in the last minute."""

    def __init__(self):
        super().__init__()
        self.seen = {}

    def filter(self, record):
        key = (
            record.name,
            record.levelno,
            record.getMessage(),
            record.exc_info[0] if record.exc_info else None,
        )
        now = time.monotonic()
        with _lock:
            last = self.seen.get(key)
            if last and now - last < REPEAT_SECONDS:
                return False
            self.seen[key] = now
            if len(self.seen) > 500:
                for k in sorted(self.seen, key=self.seen.get)[:250]:
                    del self.seen[k]
        return True


class _Recent(logging.Handler):
    def emit(self, record):
        if record.levelno >= logging.WARNING:
            recent.append(
                {
                    'at': record.created,
                    'level': record.levelname.lower(),
                    'source': record.name,
                    'message': record.getMessage()[:300],
                    'error': record.exc_info[0].__name__
                    if record.exc_info and record.exc_info[0]
                    else None,
                }
            )


def setup(data_path=None, level=logging.INFO):
    """Configure the 'bloom' logger once. data_path: the history database file."""
    root = logging.getLogger('bloom')
    if getattr(root, '_bloom_configured', False):
        return root
    root.setLevel(level)
    root.propagate = False
    fmt = logging.Formatter('%(asctime)s %(levelname)s %(name)s: %(message)s')
    handlers = [logging.StreamHandler(), _Recent()]
    if data_path and str(data_path) != ':memory:':
        try:
            folder = Path(data_path).parent / 'logs'
            folder.mkdir(mode=0o700, parents=True, exist_ok=True)
            handlers.append(
                logging.handlers.RotatingFileHandler(
                    folder / 'bloom.log', maxBytes=MAX_BYTES, backupCount=BACKUPS, encoding='utf-8'
                )
            )
        except OSError:
            pass
    for handler in handlers:
        handler.addFilter(_Repeats())
        handler.setFormatter(fmt)
        root.addHandler(handler)
    with _early_lock:
        root._bloom_configured = True
        early = _early[:]
        del _early[:]
    for log, message, error in early:
        log.error(message, exc_info=error)
    return root


def left_out(error, name, log, message):
    """An optional (Guardian) module `name`, whose import raised `error`, is left out: quietly
    when this build doesn't have it (the public tree: a ModuleNotFoundError for `name`). Any
    other error means it is there but broken: `message` is logged on `log` with the error, at
    once if setup() ran, else by setup() (imports come before the app configures logging, and
    until then 'bloom' drops everything)."""
    if isinstance(error, ModuleNotFoundError) and error.name == name:
        return
    with _early_lock:
        if not getattr(logging.getLogger('bloom'), '_bloom_configured', False):
            _early.append((log, message, error))
            return
    log.error(message, exc_info=error)


def recent_warnings():
    return list(recent)


class Throttle:
    """At most one log line per key every `seconds`, for messages that differ each time (a
    path, a count), which the handlers' identical-message filter can't hold back. allow(key)
    is None while held back, else how many were held back since the last line. Keys must
    come from a small fixed set."""

    def __init__(self, seconds=REPEAT_SECONDS, clock=time.monotonic):
        self.seconds, self.clock = seconds, clock
        self.lock = threading.Lock()
        self.last, self.held = {}, {}

    def allow(self, key):
        now = self.clock()
        with self.lock:
            last = self.last.get(key)
            if last is not None and now - last < self.seconds:
                self.held[key] = self.held.get(key, 0) + 1
                return None
            self.last[key] = now
            return self.held.pop(key, 0)
