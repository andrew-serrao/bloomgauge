"""The menu bar panel's one read (1.62): GET /api/menubar.

Click the flower in the menu bar and a small panel opens (native/MenuBarPanel.swift, the page
menubar.html). This is the one read it makes for the top of the panel: the state in words, what
Overview calls Today, Now and Balance, and the last 6, 12 or 24 clock hours as bars. Everything
comes from what the collector already holds, nothing is computed or fetched for it:

  glance    menubar_glance.for_collector: the same words, pace and badge as the icon's menu
            (Guardian's latest verdict, never computed here)
  today     confirmed earnings since local midnight, Overview's Today (daily_earnings.today_usd
            through menubar_glance.today_for; the account's hourly sum when that can't be asked)
  rate      Now, the steady 30-minute $/h (the Pulse's number; null without a live reading)
  balance   what Darkbloom last confirmed can be withdrawn (the snapshot's earnings.balance)
  bars      confirmed dollars per clock hour from the monitor's hourly totals, on Monitor's own
            hour boundaries (forecast.monitor_hour_start), oldest first, the last one the hour
            under way; an hour the ledger doesn't have is null, never $0

The panel's models, mode and Darkbloom controls are the app's own reads and routes
(/api/model-control, /api/optimizer/control, /api/autopilot, /api/model-insights): the panel
asks them exactly as Control > Now does, so a change goes through the same checks. The window
(`?hours=`) is the Overview's own choice (6, 12 or 24; 12 without one).

Mac only, read-only, nothing written. The page reads this only while the panel is open.
"""

import logging
import time
from urllib.parse import parse_qs, urlsplit

import forecast
import menubar_glance

log = logging.getLogger('bloom.menubar_panel')

PATH = '/api/menubar'
# The Overview's clock-hour windows the panel can draw (lib/hourly-earnings.ts overviewHourlyWindows
# without the 5-minute ones and the multi-day ones); 12 is the default (Andrew, Oct 16).
WINDOWS = (6, 12, 24)
DEFAULT_WINDOW = 12


def window_from(query):
    """The bars' hours from `?hours=`: 6, 12 or 24, else ValueError (a read takes no other
    parameter)."""
    values = parse_qs(query, keep_blank_values=True)
    if set(values) - {'hours'} or any(len(v) != 1 for v in values.values()):
        raise ValueError('The menu bar panel takes only ?hours=6, 12 or 24.')
    if 'hours' not in values:
        return DEFAULT_WINDOW
    try:
        hours = int(values['hours'][0])
    except ValueError:
        hours = None
    if hours not in WINDOWS:
        raise ValueError('The menu bar panel takes only ?hours=6, 12 or 24.')
    return hours


def hourly_totals(snapshot):
    """(totals, rows): the monitor's hourly rows as {start: usd} (rows of one hour add) and the
    usable rows themselves; (None, []) without a ledger."""
    monitor = snapshot.get('monitor') if isinstance(snapshot.get('monitor'), dict) else {}
    hours = monitor.get('hours')
    if not isinstance(hours, list):
        return None, []
    rows = [
        h
        for h in hours
        if isinstance(h, dict)
        and menubar_glance.finite(h.get('at'))
        and menubar_glance.finite(h.get('usd'))
    ]
    totals = {}
    for h in rows:
        start = int(h['at'])
        totals[start] = totals.get(start, 0.0) + h['usd']
    return totals, rows


def bars(snapshot, now, count):
    """(the current hour's start, `count` rows {at, usd}) oldest first; None for an hour the
    ledger doesn't have. ([] without a current snapshot or ledger.)"""
    if not menubar_glance.snapshot_fresh(snapshot, now):
        return None, []
    totals, rows = hourly_totals(snapshot)
    if totals is None:
        return None, []
    current = int(round(forecast.monitor_hour_start(rows, snapshot['at'])))
    return current, [
        {'at': start, 'usd': totals.get(start)}
        for start in (current - k * 3600 for k in range(count - 1, -1, -1))
    ]


def earnings_view(snapshot, now, count=DEFAULT_WINDOW, today=menubar_glance.LEGACY):
    """The panel's earnings block. Every figure is null while its source isn't current."""
    snapshot = snapshot if isinstance(snapshot, dict) else {}
    current = menubar_glance.snapshot_fresh(snapshot, now)
    earnings = snapshot.get('earnings') if isinstance(snapshot.get('earnings'), dict) else {}
    balance = earnings.get('balance')
    hour, rows = bars(snapshot, now, count)
    return {
        'status': earnings.get('status') if isinstance(earnings.get('status'), str) else 'unknown',
        'today': menubar_glance.today_usd(snapshot, now) if today is menubar_glance.LEGACY else today,
        'balance': balance if current and menubar_glance.finite(balance) else None,
        'rate': menubar_glance.live_pace(snapshot, now),
        'hour': hour,
        'bars': rows,
    }


def view(collector, now, window=DEFAULT_WINDOW):
    """The whole reply: {at, glance, working, earnings, network}. `glance` is null until the
    collector can say; `working` is a request in flight (menubar_glance.working_of) or null;
    `network` is what this Mac's shared data feeds (collector.network_counts) or null."""
    return {
        'at': now,
        'glance': menubar_glance.for_collector(collector, now),
        'working': menubar_glance.working_of(getattr(collector, 'snapshot', None), now),
        'earnings': earnings_view(
            getattr(collector, 'snapshot', None),
            now,
            window,
            today=menubar_glance.today_for(collector, getattr(collector, 'snapshot', None), now),
        ),
        'network': _network(collector, now),
    }


def _network(collector, now):
    counts = getattr(collector, 'network_counts', None)
    try:
        return counts(now) if counts else None
    except Exception:
        return None


def handle_get(handler, path):
    """GET /api/menubar. The Mac's own menu bar only: not on the phone listener, not in the
    setup preview (which has no relay and no glance either)."""
    if path != PATH:
        return False
    if handler.remote_view or handler.setup_preview:
        handler.send_error(404)
        return True
    try:
        window = window_from(urlsplit(handler.path).query)
    except ValueError as error:
        handler.respond_json({'error': str(error)}, 400)
        return True
    try:
        handler.respond_json(view(handler.collector, time.time(), window))
    except Exception as error:
        handler.request_failed(path, error)
    return True
