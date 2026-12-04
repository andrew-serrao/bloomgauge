"""Beta 59 Control › Now: preview, then Confirm (Andrew, Oct 10; BK Guardian's checklist B, C, D, A).

Tapping Manual, Manager or Autopilot only previews that mode on the page (pure UI state: GETs
only, nothing here runs). Confirm is ONE request, POST /api/optimizer/control
{'action': 'confirm-mode', ...}, that commits the mode with its models and options together:

- every check runs first (the request's shape, the control status the page saw, the models, the
  provider, Autopilot, anything else changing models); a refusal changes nothing;
- then ONE state change carries the mode (and modeChangedAt, once), the models and the options,
  and at most ONE Darkbloom command follows from it, through the path that already sends it:
  a Manual pick (manual_selection.admit), a Manual set (admit_set), the Manager's On intent
  (OptimizerControl.action, whose commit applies the options: advance) or its pick-as-a-trip;
- the same request ID sent again (a lost reply) is answered from its receipt, never sent twice;
  the same ID with another body is refused.

Manual: {'mode': 'manual', 'models': [1..MAX_SET], 'expectedProvider', 'expectedSession',
'verifyRuntime', 'runFor': 0 | 1 | 4 | 8, 'then': 'previous' | 'manager' | 'autopilot'}. The
Manager goes off in the same change as the pick. A timed run (runFor > 0, one model; timed sets
are for 1.60) is the Manager-off trial (optimizer.manual_trial_tick): its deadline is stored,
and at the end it goes where 'then' says.

Manager: {'mode': 'manager', 'change': model | None, 'home': model | None} (+ 'expectedProvider',
and 'models' + 'demandPolicy' for a first plan, as On takes them). 'change' (the "Change model"
select; empty: no move) runs that model now as the Manager's trip, never a pin: the home stays and
"Go back" returns to it. 'home' (the "Home model" select) is the model the Manager returns to
(manager.CHOSEN_SOURCE). 'follow': true (the "Run" select's Recommended) lets go of a model you
chose and has the Manager run the recommended model (recommend.follow), never with 'change' or
'home'. With the Manager off, Confirm is On (its takeover when the serving
selection is one it can't hold), and the options land with it.

Autopilot keeps its own Join / Turn off request (/api/autopilot), confirmed on the page the same way.
"""

import copy
import time
import uuid

import bloom_events
import control_log
import manager
from manual_selection import MAX_SET

RUN_FOR = (0, 1, 4, 8)
THEN = ('previous', 'manager', 'autopilot')
RECEIPTS = 32
MANUAL_KEYS = {
    'action',
    'requestId',
    'mode',
    'expectedControl',
    'expectedProvider',
    'expectedSession',
    'verifyRuntime',
    'models',
    'runFor',
    'then',
}
MANAGER_KEYS = {
    'action',
    'requestId',
    'mode',
    'expectedControl',
    'expectedProvider',
    'change',
    'home',
    'follow',
    'models',
    'demandPolicy',
}


def digest(value):
    from optimizer_control import digest as control_digest

    return control_digest(value)


def model_id(value):
    return isinstance(value, str) and 0 < len(value) <= 200 and len(manager.members(value)) == 1


def receipt(state, request_id):
    return next(
        (r for r in state.get('modeConfirms') or [] if r.get('id') == request_id),
        None,
    )


def record(state, request_id, signature, mode, now):
    """The receipt, written in the same state change as what it confirms."""
    state['modeConfirms'] = (
        list(state.get('modeConfirms') or [])
        + [{'id': request_id, 'signature': signature, 'mode': mode, 'at': now}]
    )[-RECEIPTS:]


def validate(data):
    """The request's shape, before anything is read or changed. Returns it with a canonical ID."""
    if not isinstance(data, dict) or data.get('action') != 'confirm-mode':
        raise ValueError('Refresh, then confirm again.')
    try:
        request_id = str(uuid.UUID(data.get('requestId', '')))
    except (ValueError, TypeError, AttributeError):
        raise ValueError('A valid request ID is required.') from None
    mode = data.get('mode')
    if mode == 'autopilot':
        raise ValueError('Join or turn off Autopilot with its own button.')
    if mode not in ('manual', 'manager'):
        raise ValueError('Choose Manual or Manager.')
    if not isinstance(data.get('expectedControl'), str) or not data['expectedControl']:
        raise ValueError('Refresh, then confirm again.')
    if mode == 'manual':
        if set(data) - MANUAL_KEYS or not {
            'models',
            'expectedProvider',
            'expectedSession',
            'verifyRuntime',
        } <= set(data):
            raise ValueError('Refresh the model list, then confirm again.')
        models = data['models']
        if (
            not isinstance(models, list)
            or not 1 <= len(models) <= MAX_SET
            or not all(model_id(m) for m in models)
            or len(set(models)) != len(models)
        ):
            raise ValueError('Choose 1 to %d models from the list.' % MAX_SET)
        if not isinstance(data['verifyRuntime'], bool):
            raise ValueError('Refresh the model list, then confirm again.')
        run_for = data.get('runFor', 0)
        if type(run_for) is not int or run_for not in RUN_FOR:
            raise ValueError('Choose until you change it, 1 h, 4 h or 8 h.')
        then = data.get('then')
        if run_for and then not in THEN:
            raise ValueError('Choose where it goes after: back, the Manager or Autopilot.')
        if not run_for and then is not None:
            raise ValueError('“Then” goes with a timed run only.')
        if run_for and len(models) > 1:
            raise ValueError('A timed run takes one model for now.')
    else:
        if set(data) - MANAGER_KEYS:
            raise ValueError('Refresh, then confirm again.')
        for key in ('change', 'home'):
            value = data.get(key)
            if value not in (None, '') and not model_id(value):
                raise ValueError('Choose a model from the list.')
        if data.get('follow') not in (None, False, True):
            raise ValueError('Refresh, then confirm again.')
        if data.get('follow') and (data.get('change') or data.get('home')):
            raise ValueError('Choose Recommended or a model, not both.')
    return {**data, 'requestId': request_id}


class ModeConfirm:
    def __init__(self, control):
        self.c = control  # optimizer_control.OptimizerControl
        self.o = control.o

    def answer(self, request_id):
        with self.o.lock:
            row = copy.deepcopy(receipt(self.o.state, request_id)) or {}
        return {
            **self.c.snapshot(),
            'confirm': {
                'id': request_id,
                'mode': row.get('mode'),
                'at': row.get('at'),
                'status': 'accepted',
            },
        }

    def action(self, data, source='mac'):
        body = validate(data)
        request_id = body['requestId']
        signature = digest(body)
        o = self.o
        with o.lock:
            old = receipt(o.state, request_id)
            if old:
                if old.get('signature') != signature:
                    raise ValueError('This request ID was already used for another choice.')
                return self.answer(request_id)  # a lost reply: answered, nothing sent again
        view = self.c.snapshot()
        if body['expectedControl'] != view.get('controlVersion'):
            raise ValueError('The status changed. Review it, then confirm again.')
        if body['mode'] == 'manual':
            self.manual(body, source, signature)
        else:
            self.manager(body, source, signature, view)
        return self.answer(request_id)

    # ---- Manual ----

    def manual(self, body, source, signature):
        o = self.o
        request_id = body['requestId']
        run_for, then = body.get('runFor', 0), body.get('then')
        if then == 'autopilot':
            if source != 'mac':
                raise ValueError('Choose Autopilot after the run on the Mac.')
            if getattr(o, 'autopilot_view', None) is None:
                raise ValueError('Darkbloom Autopilot isn’t available on this Mac.')
        if then == 'manager':
            with o.lock:
                first = o.state.get('startedAt') is None
            if first:
                raise ValueError('Turn the Manager on once first, then it can take over after a run.')

        def commit(state, now):
            if state.get('mode') != 'observe' or manager.active(state):
                # The Manager goes off in this same change: a pin, a trip, a takeover or a
                # recovery it had in hand are released, as Manual does (pause_automatic).
                manager.release(state)
                bloom_events.hint('user-off')
                state['mode'] = 'observe'
                state.pop('demandProposal', None)
                state['modeChangedAt'] = now
            record(state, request_id, signature, 'manual', now)

        confirm = {'commit': commit, 'manager': False, 'runFor': RUN_FOR[1:], 'then': then}
        common = {
            'requestId': request_id,
            'expectedProvider': body['expectedProvider'],
            'expectedSession': body['expectedSession'],
            'verifyRuntime': body['verifyRuntime'],
        }
        selection = o.manual_selection
        o.chosen_at = time.time()  # the person chose (setup's Manager-on steps aside)
        if len(body['models']) == 1:
            inner = {'action': 'select', 'model': body['models'][0], **common}
            if run_for:
                inner['trialHours'] = run_for
            selection.admit(inner, source, confirm=confirm)
        else:
            inner = {'action': 'select-set', 'models': list(body['models']), **common}
            selection.admit_set(inner, source, confirm=confirm)
        self.settle(request_id, signature, 'manual')
        # The page reads Manual at once, as after Manual's own request (the worker's next
        # projection says the rest).
        with o.lock:
            version = o.control_version()
        with self.c.cache_lock:
            self.c.view['lastRequestId'] = request_id
            self.c.view['controlVersion'] = digest([version, request_id])
            self.c.view['actualMode'] = 'observe'
            self.c.view['automatic'] = {
                'mode': 'manual',
                'phase': 'manual',
                'detail': 'Manual: the models you chose.',
                'canEnable': False,
            }
        self.c.wake.set()

    def settle(self, request_id, signature, mode):
        """An admission that answered from its own receipt (the same ID, sent again after this
        receipt was lost) wrote no Confirm receipt: write it now. Never a second command."""
        o = self.o
        with o.lock:
            if receipt(o.state, request_id) is None:
                record(o.state, request_id, signature, mode, time.time())
                o.save()

    # ---- Manager ----

    def manager(self, body, source, signature, view):
        o = self.o
        request_id = body['requestId']
        rows = {m.get('id'): m for m in view.get('models') or [] if isinstance(m, dict)}
        current = view.get('currentModel')
        if body.get('follow') is True:
            return self.manager_follow(body, source, signature, view)
        change = body.get('change') or None
        home = body.get('home') or None
        for model in (change, home):
            if model and not (rows.get(model) or {}).get('available'):
                raise ValueError(
                    (rows.get(model) or {}).get('reason')
                    or '%s can’t run on this Mac now.' % manager.model_name(o, model)
                )
        pool = [x for x in view.get('selected') or [] if isinstance(x, str) and x]
        if home and pool and not manager.in_pool(home, pool):
            # The Manager holds only models in its saved pool (its takeover and moves): say so
            # now, never a generic refusal after Confirm (BK Guardian, Oct 13).
            raise ValueError(
                '%s isn’t in the Manager’s models. Add it in Manager Switching Rules first.'
                % manager.model_name(o, home)
            )
        with o.lock:
            on = manager.active(o.state)
            m = o.state.get('manager') if isinstance(o.state.get('manager'), dict) else {}
            saved = (m.get('home') or {}).get('model')
            pinned_home = manager.pinned(m.get('home'))
            first = o.state.get('startedAt') is None
        if home == saved and manager.held_home((m or {}).get('home')):
            home = None  # already your home model
        target_home = home or saved
        if on and change and change == saved and change != current and (not home or home == saved):
            # The Manager is away from its home on a trial or rule trip: this pick is the way back.
            control_log.note('go-home', change)
            return self.manager_go_home(request_id, signature, change)
        if change and (change == current or change == target_home):
            # What runs already, or the home the Manager goes back to by itself: no trip.
            change = None
        if change:
            if first:
                raise ValueError('Turn the Manager on once first, then change its model.')
            # More models offered than the launch agent names (optimizer_control's 'wider-list',
            # the last blocker it reports): this pick replaces that list, so it is not held back.
            blocker = view['automatic'].get('blocker') or {}
            if (
                not on
                and not view['automatic'].get('canEnable')
                and blocker.get('code') != 'wider-list'
            ):
                raise ValueError(view['automatic'].get('detail') or 'The Manager can’t start now.')
            control_log.note('change-model', change)
            self.manager_change(body, source, signature, change, home, on)
        elif not on:
            # A model kept under the Manager earlier (a pin) survives Manager off and Manual. The
            # app reads a Manager holding a pin as Manual, so On would look like it flipped
            # straight back (1.64 report, Qwen 3.5 9B). You asked for the Manager, so On lets go
            # of it and the Manager runs Recommended. It no longer becomes your pick by itself
            # (Oct 30: On from the phone at 06:51 left Andrew's Mac on "Your pick" he never chose
            # that morning); a pick is only ever the one you choose in this Confirm.
            control_log.note('manager', home, True)
            self.manager_on(body, source, signature, home, view, release=pinned_home and not home)
        elif home or pinned_home:
            # A pinned model (the Manager on, your model kept) reads as Manual in the app, so a
            # Manager Confirm on it has no home to change: hand the pin to the Manager as its
            # home model, which stays running (TerryG, 1.62: "it still shows manual").
            control_log.note('set-home', home or saved)
            self.manager_home(request_id, signature, home or saved)
        else:
            raise ValueError('Nothing to change: the Manager is on with this model.')

    def manager_follow(self, body, source, signature, view):
        """Run = Recommended: a model you chose is let go of (it keeps running: following starts
        from what serves and moves only after recommend.LEAD_SECONDS) and the Manager runs the
        recommended model. With the Manager off it comes on in the same Confirm."""
        o = self.o
        request_id = body['requestId']
        with o.lock:
            on = manager.active(o.state)
            busy = manager.change_busy(o.state, 'run the recommended model') if on else None
        if busy:
            raise busy
        if not on:
            self.manager_on(body, source, signature, None, view)
        with o.lock:
            m = o.state.setdefault('manager', {})
            if manager.held_home(m.get('home')):
                m.pop('home')
                for key in ('homeRetry', 'retryAt', 'arming', 'homeNoticeLast'):
                    m.pop(key, None)
            if on:
                record(o.state, request_id, signature, 'manager', time.time())
            o.save()
        o.manager.set_following(True, time.time())
        self.c.wake.set()

    def manager_go_home(self, request_id, signature, home):
        """Change model = the home, while the Manager is away on a trial or a rule trip: the same
        end as "Go back now" (manager.end_excursion_now). A switch on network pay evidence has no
        hand exit: the Manager returns when that pay stops being ahead."""
        o = self.o
        o.manager.end_excursion_now(
            time.time(),
            missing='%s isn’t a trip to end. The Manager goes back to it by itself.'
            % manager.model_name(o, home),
        )
        self.settle(request_id, signature, 'manager')
        self.c.wake.set()

    def manager_change(self, body, source, signature, change, home, on):
        """"Change model": the Manager's trip to `change` (its trial "until you end it": not a pin;
        the home stays and Go back returns to it). With the Manager off it comes on in the same
        change, and reads on once the pick lands (as any pick under the Manager)."""
        o = self.o
        request_id = body['requestId']
        snapshot = o.manual_snapshot(remote=source == 'phone')
        rows = {m.get('id'): m for m in snapshot.get('models') or []}

        def commit(state, now):
            if not manager.active(state):
                bloom_events.hint('user-on')
                state['mode'] = 'demand'  # manual_queued below then records the trip
                state['modeChangedAt'] = now
            if home:
                m = state.get('manager') if isinstance(state.get('manager'), dict) else {}
                state['manager'] = m
                m['home'] = manager.chosen_home(home, now)
            record(state, request_id, signature, 'manager', now)

        inner = {
            'action': 'select',
            'requestId': request_id,
            'model': change,
            'expectedProvider': body.get('expectedProvider')
            or (snapshot.get('providerControl') or {}).get('version')
            or '',
            'expectedSession': snapshot.get('session') or '',
            'verifyRuntime': bool((rows.get(change) or {}).get('requiresRuntimeVerification')),
            'trialHours': 0,
        }
        o.chosen_at = time.time()
        o.manual_selection.admit(
            inner, source, confirm={'commit': commit, 'manager': True, 'then': None}
        )
        self.settle(request_id, signature, 'manager')

    def manager_on(self, body, source, signature, home, view, release=False):
        """The Manager off → on: its On intent (same checks; the takeover when it can't hold what
        serves), carrying the home choice and modeChangedAt to its one commit (advance)."""
        o = self.o
        request_id = body['requestId']
        inner = {
            'action': 'set-automatic',
            'enabled': True,
            'requestId': request_id,
            'expectedControl': body['expectedControl'],
        }
        for key in ('expectedProvider', 'models', 'demandPolicy'):
            if key in body:
                inner[key] = body[key]
        with o.lock:  # nothing runs between On's admission and its options
            self.c.action(inner, source)
            op = self.c.operation
            if not op or op.get('id') != request_id:
                raise ValueError('The Manager couldn’t start. Review its status.')
            op['confirm'] = True
            if release:
                op['releasePin'] = True  # optimizer_control's commit drops the pin
            if home:
                op['homeChoice'] = home
                takeover = op.get('takeover')
                if isinstance(takeover, dict) and takeover.get('target') != home:
                    label = manager.model_name(o, home)
                    op['takeover'] = {
                        'target': home,
                        'label': label,
                        'detail': manager.takeover_text(o, home),
                    }
            record(o.state, request_id, signature, 'manager', time.time())
            o.save()
            self.c.save()
            with self.c.cache_lock:
                if isinstance(op.get('takeover'), dict) and isinstance(
                    self.c.view.get('automatic'), dict
                ):
                    self.c.view['automatic']['takeover'] = copy.deepcopy(op['takeover'])

    def manager_home(self, request_id, signature, home):
        """The Manager on: the home model you chose, in one state change. The Manager returns to
        it by its normal move when something else runs."""
        o = self.o
        with o.lock:
            busy = manager.change_busy(o.state, 'choose the model')
            if busy:
                raise busy
            o.update_guard.require_available()
            before = copy.deepcopy(o.state)
            now = time.time()
            m = o.state.setdefault('manager', {})
            m['home'] = manager.chosen_home(home, now)
            for key in ('homeNotice', 'homeNoticeLast', 'homeRetry', 'retryAt', 'arming'):
                m.pop(key, None)
            m['lastAction'] = {'action': 'home', 'model': home, 'at': now, 'success': True}
            o.state.pop('demandProposal', None)
            record(o.state, request_id, signature, 'manager', now)
            try:
                o.save()
            except Exception:
                o.state = before
                raise
        self.c.wake.set()
