"""Alert when no model has been loaded for 15 minutes (Task 6, Oct 27 2026; Andrew OK'd the design).

Oct 26: Autopilot's Join restarted Darkbloom and Qwen 3.6 35B then failed to load (about 4 GB
short of free memory). Nothing was loaded 6:07-7:25 PM and BloomGauge said nothing: under Autopilot
it may not send model commands, and no live code watched for an empty Mac (the stall ladder starts
from a loaded model; the one planned notice, `autopilot_unloaded`, lives in the log-only shadow
loop).

This only watches and tells. It sends no command to Darkbloom, restarts nothing and changes no
setting, so it can't cost the Mac any earning time. Its notices go through the Problems kind
(alerts.Channel.enqueue_notice): Mac and phone, also in quiet hours. The "loaded again" note is
good news, so quiet hours hold it.

An episode is a run of readings in which Darkbloom's daemon-state is fresh and lists no warm
model. The clock counts that time only:
- a stale state (Mac asleep, Darkbloom closed or stopped on purpose) counts nothing, and after a
  gap of GAP_SECONDS the episode is over (with any notice it had not sent) and the next empty
  reading starts a new one; a reading counts STEP_SECONDS at most, so a short gap is not time;
- a warm model ends the episode;
- time while BloomGauge's own switch, a Darkbloom update, or Darkbloom's own drain or load is under
  way is paused (a load it has already refused for memory this episode is over, so that time
  counts), never longer than CEILING_SECONDS in all;
- Darkbloom's "free when idle" setting, its availability schedule and BloomGauge's Pause on
  battery (or a Darkbloom add-on's hold, and 5 minutes after) make an empty Mac expected, so they
  end the episode without a word.
After WAIT_SECONDS an alert goes out, a reminder after REMIND_SECONDS, and, only after an alert, a
note when a model is loaded again. One episode, one of each (the event ids carry its start).
"""

import logging
import math
import threading
import time

import bloom_events
import provider_reporting
from model_combinations import selection_key, selection_label
from model_readiness import load_errors

log = logging.getLogger('bloom.no_model')

WAIT_SECONDS = 15 * 60  # empty this long before the first alert
REMIND_SECONDS = 60 * 60  # an episode this old with an alert already sent gets one reminder
CEILING_SECONDS = 3 * WAIT_SECONDS  # paused time can't hold the first alert back longer than this
GAP_SECONDS = 180  # no empty reading for this long (a relaunch takes seconds): a new episode
STEP_SECONDS = 30  # one reading counts this much empty time at most (ticks come every ~5 s)
CURRENT_SECONDS = 120  # a refusal this long before the episode began still explains it
SAVE_SECONDS = 60  # the episode is saved this often (a relaunch can pick it up again)
RETRY_SECONDS = 30  # a notice the phone queue or channel refused is tried again this often
NOTE_FRESH_SECONDS = 3 * 3600  # the "loaded again" note is held back by quiet hours this long
LATE_SECONDS = 300  # a notice sent later than this says when it happened
CONTEXT_SECONDS = 60  # provider.toml and the launch agent are read this often
KEY = 'no-model-watch'  # history.cache key of the saved episode

TITLE = 'BloomGauge · no model loaded for %d min' % (WAIT_SECONDS // 60)
REMIND_TITLE = 'BloomGauge · still no model loaded'
BACK_TITLE = 'BloomGauge · model loaded again'
LEAD = 'Your Mac isn’t earning.'
FIX = 'Open BloomGauge to fix it.'
BODY_MEMORY = (
    LEAD + ' Darkbloom couldn’t load your model: it needs about %d GB more free memory. ' + FIX
)
BODY_MEMORY_UNKNOWN = LEAD + ' Darkbloom couldn’t load your model because memory is short. ' + FIX
BODY_AUTOPILOT = (
    LEAD + ' Autopilot is on but hasn’t loaded a model. Open BloomGauge to see your options.'
)
BODY_OTHER = LEAD + ' Open BloomGauge to see why.'
BODY_REMIND = 'Your Mac has now gone an hour without a model. ' + FIX
BODY_BACK = '%s is loaded. Your Mac was idle for %d min.'


def finite(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def reading(raw, now):
    """'empty' (Darkbloom wrote its state just now and lists no warm model), 'loaded' (a model
    is warm, or a request runs), or None when it can't be told: no fresh state, or no
    `warm_models` list (an older Darkbloom, or a file that isn't what it should be)."""
    if not isinstance(raw, dict) or not provider_reporting.state_fresh(raw, now):
        return None
    warm = raw.get('warm_models')
    if not isinstance(warm, list):
        return None
    if warm or raw.get('inference_active') is True:
        return 'loaded'
    return 'empty'


def autopilot_on(raw, now):
    """Darkbloom Autopilot is enrolled (any phase). False without the Guardian modules (the
    public tree) or when the state can't be read."""
    try:
        import guardian_modes

        return guardian_modes.autopilot_phase(raw, now) != 'off'
    except Exception:
        return False


def memory_errors(raw, since=None):
    """This session's memory refusals (model_readiness.load_errors) that can explain an empty Mac
    since `since`. Darkbloom keeps last_model_load_error for its whole session, so one from well
    before the Mac emptied says nothing about it: neither why it is empty nor whether a load now
    is a new one."""
    last = raw.get('last_model_load_error')
    if (
        since is not None
        and isinstance(last, dict)
        and finite(last.get('at'))
        and last['at'] < since - CURRENT_SECONDS
    ):
        raw = {**raw, 'last_model_load_error': None}
    return [e for e in load_errors(raw).values() if e.get('memory')]


def why(raw, now, since=None):
    """('memory', GB or None), ('autopilot', None) or ('other', None): what Darkbloom itself says
    about the empty Mac. A memory refusal this session (last_model_load_error) comes first, with
    the GB it was short when its message says so."""
    errors = memory_errors(raw, since)
    if errors:
        short = [
            e['needGB'] - e['freeGB']
            for e in errors
            if finite(e.get('needGB')) and finite(e.get('freeGB')) and e['needGB'] > e['freeGB']
        ]
        return 'memory', max(1, round(max(short))) if short else None
    if autopilot_on(raw, now):
        return 'autopilot', None
    return 'other', None


def alert_body(reason, gb):
    if reason == 'memory':
        return BODY_MEMORY % gb if gb else BODY_MEMORY_UNKNOWN
    return BODY_AUTOPILOT if reason == 'autopilot' else BODY_OTHER


def model_label(models):
    """The loaded model as a notification names it (a pair as 'A + B')."""
    names = sorted(m for m in models if isinstance(m, str) and m)
    return selection_label(selection_key(names)) if selection_key(names) else ', '.join(names[:2])


def clock_label(at):
    return time.strftime('%I:%M %p', time.localtime(at)).lstrip('0')


def read_skip(o, now):
    """'idle' when you chose Darkbloom's "free when idle" setting, 'schedule' during the off hours
    of its availability schedule (an empty Mac is what you asked for), else None. Settings that
    can't be read never silence the alert, apart from manager.idle_unload_chosen's own rule (an
    unreadable idle setting counts as chosen)."""
    try:
        import manager

        try:
            options = list(o.read_options()[1])
        except Exception:
            options = list(o.config_options())
        if manager.idle_unload_chosen(o.home, options):
            return 'idle'
    except Exception:
        log.exception('The idle setting could not be read')
    try:
        import guardian_modes

        if guardian_modes.unavailable(o.home, list(o.config_options()), now):
            return 'schedule'
    except Exception:
        pass  # the public tree has no schedule module; an unreadable schedule is not a reason
    return None


def pause_skip(o, now):
    """'pause' while BloomGauge's Pause on battery or a Darkbloom add-on holds Darkbloom
    (guardian_pause.PauseOnBattery.holds: every model is unloaded on purpose, and `lifecycle`
    still says serving), and for the minutes after it ends (ended_lately: models reload on
    demand). pause_on_battery is None in the public tree. A pause that can't be read never
    silences the alert."""
    try:
        pause = getattr(o, 'pause_on_battery', None)
        if pause is not None and (pause.holds() or pause.ended_lately(now)):
            return 'pause'
    except Exception:
        pass
    return None


class NoModelWatch:
    def __init__(self, history, clock=time.time):
        self.h, self.clock = history, clock
        self.lock = threading.Lock()
        self.pending = []  # notices decided but not yet taken by a channel
        self.saved_at = 0.0
        self.skip, self.skip_at = None, None
        self.episode = self.restore()

    # --- saved episode -----------------------------------------------------------------------

    def restore(self):
        try:
            saved = self.h.cache(KEY)
        except Exception:
            return None
        if not isinstance(saved, dict) or not all(
            finite(saved.get(k)) for k in ('start', 'last', 'counted')
        ):
            return None
        episode = {k: saved[k] for k in ('start', 'last', 'counted')}
        for k in ('alerted', 'reminded'):
            episode[k] = saved[k] if finite(saved.get(k)) else None
        episode['flagged'] = saved.get('flagged') is True
        return episode

    def save(self, now, force=False):
        if not force and 0 <= now - self.saved_at < SAVE_SECONDS:
            return
        self.saved_at = now
        try:
            self.h.cache(KEY, dict(self.episode) if self.episode else {})
        except Exception:
            log.exception('Could not save the no-model episode')

    # --- reading -----------------------------------------------------------------------------

    def observe(self, raw, now, context=None):
        """One reading of daemon-state. `context`: a callable taking the episode's start (now, if
        there is none yet) and returning (skip, excused), called only while the Mac is empty."""
        state = reading(raw, now)
        with self.lock:
            episode = self.episode
            if episode is not None and not 0 <= now - episode['last'] <= GAP_SECONDS:
                # Out of sight since its last empty reading (asleep, Darkbloom closed, BloomGauge
                # not running): that episode is over, and so is any notice it had not sent.
                self.end(raw, now)
            if state is None:
                return  # can't tell: counts nothing, ends nothing
            if state == 'loaded':
                self.end(raw, now)
                return
            episode = self.episode
            skip, excused = (
                context(episode['start'] if episode else now) if context else (None, None)
            )
            if skip:
                self.end(raw, now, told=False)
                return
            if episode is None:
                episode = self.episode = {
                    'start': now,
                    'last': now,
                    'counted': 0.0,
                    'alerted': None,
                    'reminded': None,
                    'flagged': False,
                }
                self.save(now, force=True)
            else:
                if excused is None:
                    episode['counted'] += min(now - episode['last'], STEP_SECONDS)
                episode['last'] = now
            self.decide(episode, raw, now)
            self.save(now)

    def decide(self, episode, raw, now):
        elapsed = now - episode['start']
        if (
            episode['alerted'] is None
            and not self.queued('alert')
            and (episode['counted'] >= WAIT_SECONDS or elapsed >= CEILING_SECONDS)
        ):
            reason, gb = why(raw, now, episode['start'])
            if not episode['flagged']:
                episode['flagged'] = True
                bloom_events.emit(
                    'nomodel.alert', minutes=round(max(episode['counted'], 0) / 60), why=reason
                )
            self.queue('alert', episode, TITLE, alert_body(reason, gb), now)
        if (
            episode['alerted'] is not None
            and episode['reminded'] is None
            and elapsed >= REMIND_SECONDS
            and not self.queued('remind')
        ):
            self.queue('remind', episode, REMIND_TITLE, BODY_REMIND, now)

    def end(self, raw, now, told=True):
        """The episode is over: a model is loaded again (told), or the Mac is empty on purpose."""
        episode, self.episode = self.episode, None
        # An alert or reminder the channel never took is moot now; a note still goes.
        self.pending = [p for p in self.pending if p['kind'] == 'note']
        if episode is None:
            return
        self.save(now, force=True)
        if not told or not episode['flagged']:
            return
        # Seen to the end, or the Mac was out of sight (asleep, Darkbloom closed) since its last
        # empty reading: then the minutes stop there and no note says it is back.
        seen = 0 <= now - episode['last'] <= GAP_SECONDS
        minutes = max(1, round(((now if seen else episode['last']) - episode['start']) / 60))
        bloom_events.emit('nomodel.clear', minutes=minutes)
        if seen and episode['alerted'] is not None:
            models = raw.get('warm_models') if isinstance(raw, dict) else None
            label = model_label(models if isinstance(models, list) else []) or 'A model'
            self.queue('note', episode, BACK_TITLE, BODY_BACK % (label, minutes), now, calm=True)

    # --- notices -----------------------------------------------------------------------------

    def queued(self, kind):
        return any(p['kind'] == kind for p in self.pending)

    def queue(self, kind, episode, title, body, now, calm=False):
        suffix = {'alert': '', 'remind': '-1h', 'note': '-back'}[kind]
        self.pending.append(
            {
                'kind': kind,
                'key': 'no-model-%d%s' % (episode['start'], suffix),
                'start': episode['start'],
                'title': title,
                'body': body,
                'at': now,
                'next': now,
                'calm': calm,
            }
        )

    def send_pending(self, account, push, now):
        """Hand the decided notices to the Problems channel (alerts.Channel). A refused one (phone
        queue busy, nobody to receive it) is tried again every RETRY_SECONDS while its episode
        lasts; the note, held by quiet hours, for NOTE_FRESH_SECONDS."""
        with self.lock:
            items = [p for p in self.pending if now >= p['next']]
        for item in items:
            if item['kind'] == 'note' and now - item['at'] > NOTE_FRESH_SECONDS:
                self.drop(item)
                continue
            body = item['body']
            if now - item['at'] > LATE_SECONDS:  # held back: say when it happened
                body = '%s (at %s)' % (body, clock_label(item['at']))
            try:
                taken = push.enqueue_notice(
                    account,
                    item['key'],
                    item['title'],
                    body,
                    **({'urgent': False} if item['calm'] else {}),
                ) or push.has_event(account, item['key'])
            except Exception:
                log.exception('The no-model notice could not be sent')
                taken = False
            with self.lock:
                if not taken:
                    item['next'] = now + RETRY_SECONDS
                    continue
                self.pending = [p for p in self.pending if p is not item]
                episode = self.episode
                if episode and episode['start'] == item['start']:
                    if item['kind'] == 'alert':
                        episode['alerted'] = now
                    elif item['kind'] == 'remind':
                        episode['reminded'] = now
                    self.save(now, force=True)

    def drop(self, item):
        with self.lock:
            self.pending = [p for p in self.pending if p is not item]

    # --- the notification loop's one call ------------------------------------------------------

    def tick(self, account, device, raw, now, optimizer, busy, push):
        """Called with every notification-loop tick (collector.notification_loop). Reads
        daemon-state, never writes to Darkbloom or to the optimizer."""
        self.observe(raw, now, context=lambda since: self.context(optimizer, now, busy, raw, since))
        self.send_pending(account, push, now)

    def context(self, o, now, busy, raw, since):
        if self.skip_at is None or not 0 <= now - self.skip_at < CONTEXT_SECONDS:
            self.skip, self.skip_at = read_skip(o, now), now
        skip = pause_skip(o, now) or self.skip  # a pause starts and ends within seconds: not cached
        excused = 'switch' if busy else None
        if excused is None:
            try:
                import manager

                if manager.darkbloom_updating(o, now):
                    excused = 'update'
                elif manager.provider_busy(raw) and not memory_errors(raw, since):
                    excused = 'provider'  # its own drain or load; a refused load is not one
            except Exception:
                excused = None
        return skip, excused
