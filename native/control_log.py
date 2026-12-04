"""The owner's own control requests in the event log (control.request, bloom_events.py).

Each request to OptimizerControl.action or Optimizer.control_action (the Mac's page, the phone,
the setup cards) writes one line when it is answered: what it asked for, the model it named, on or
off for a toggle, where it came from, and whether it was taken, refused or failed. Before this a
pick of the home model during a trip (ModeConfirm.manager_go_home) left only the Manager's own
manager.decide end-excursion, which reads the same as the Manager ending it by itself (Andrew's
Mac, Oct 27 19:27 and 19:51 CDT).

A request answered inside another (Confirm's Manager on goes through action again) writes once,
for the outer one. ModeConfirm says what a Confirm turned out to be with note(). Log-only: the
request returns or raises exactly as before.
"""

import contextlib
import functools
import threading

import bloom_events

# The request's action -> control.request what, where the two differ.
WHAT = {
    'end-excursion': 'go-back',
    'restart-darkbloom': 'restart',
    'force-restart-darkbloom': 'force-restart',
    'recheck-warmup': 'recheck',
    'set-automatic': 'manager',
    'follow-recommended': 'follow',  # PR #130: {'action', 'on'}
    'manager-explore': 'explore',  # Let the Manager try new models: {'action', 'on'}
}
# Refusals with a reason the page shows (collector.py respond_refusal); anything else failed.
REFUSED = (ValueError, TypeError, KeyError)

_local = threading.local()


@contextlib.contextmanager
def by(why):
    """Requests sent inside this block are written with `why` (setup's own, not the owner's)."""
    old = getattr(_local, 'why', None)
    _local.why = why
    try:
        yield
    finally:
        _local.why = old


def note(what, model=None, on=None):
    """Inside a request: what it turned out to be (a Confirm that is the way home, a new home)."""
    if getattr(_local, 'depth', 0):
        _local.what, _local.model, _local.on = what, model, on


def _start(data):
    """(what, model, on) for a request, or None when it is not one to write (Refresh)."""
    action = data.get('action')
    if not isinstance(action, str) or action == 'refresh':
        return None
    if action == 'confirm-mode':
        models = data.get('models')
        single = models[0] if isinstance(models, list) and len(models) == 1 else None
        return ('manual', single, None) if data.get('mode') == 'manual' else ('manager', None, True)
    what = WHAT.get(action, action)
    if what not in bloom_events.CONTROLS:
        return None
    enabled = data.get('enabled', data.get('on'))
    model = data.get('model')
    on = enabled if type(enabled) is bool else None
    return what, model if isinstance(model, str) else None, on


def logged(method):
    """Wraps a control entry point taking (data, source)."""

    @functools.wraps(method)
    def wrapper(self, data, source='mac', *args, **kwargs):
        start = None
        if not getattr(_local, 'depth', 0) and isinstance(data, dict):
            try:
                start = _start(data)
            except Exception:
                start = None
        if start is None:
            return method(self, data, source, *args, **kwargs)
        _local.depth = 1
        _local.what, _local.model, _local.on = start
        result = 'failed'
        try:
            value = method(self, data, source, *args, **kwargs)
            result = 'ok'
            return value
        except REFUSED:
            result = 'refused'
            raise
        finally:
            _local.depth = 0
            try:
                bloom_events.emit(
                    'control.request',
                    what=_local.what,
                    model=_local.model,
                    on=_local.on,
                    from_=source,
                    why=getattr(_local, 'why', None) or 'user',
                    result=result,
                )
            except Exception:
                pass  # log-only

    return wrapper
