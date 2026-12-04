"""Setup's "Let the Manager run the recommended model (Manager on)" line.

Andrew (Sep 30): ticked by default on a new install's one setup screen. The person's Agree
saves the choice (a visible, ticked line and the Agree press are the explicit action):
- If Darkbloom is running with a model at Agree, the Manager turns on then.
- Otherwise it turns on the first time this Mac is seen serving (darkbloom_setup's servedAt).
- Unticked: nothing, ever.

It goes through the Optimizer's own Manager-on path, optimizer_control.action with a
'set-automatic' request built exactly as the Optimizer builds it (automaticRequest and
initialOptimizerModels in lib/optimizer-control.ts): this Mac's allowed model set, not only
the current model. A mode choice the person makes in Optimizer before then wins, and the
saved choice is dropped. Existing installs never get a choice here: setup doesn't run.
"""

import copy
import logging
import threading
import uuid

import bloom_log  # noqa: F401
import control_log

log = logging.getLogger('bloom.setup_manager')

KEY = 'setup-manager-v1'
RETRY_SECONDS = 30  # while it can't turn on yet (roster match, fresh readings, a busy provider)
STATUSES = ('declined', 'pending', 'sent', 'superseded')


def valid(state):
    return (
        type(state) is dict
        and state.get('schema') == 1
        and state.get('status') in STATUSES
        and state.get('when') in ('now', 'first-serve', None)
        and type(state.get('at')) in (int, float)
    )


def automatic_request(view, request_id):
    """The Optimizer's Manager-on request for this control view (automaticRequest(state, true)
    with initialOptimizerModels): the saved selection or every available model, with the
    current one first, at most 16; the manager strategy for a first plan."""
    request = {
        'action': 'set-automatic',
        'enabled': True,
        'requestId': request_id,
        'expectedControl': view['controlVersion'],
    }
    if view.get('providerVersion'):
        request['expectedProvider'] = view['providerVersion']
    if view.get('firstPlan'):
        available = [m['id'] for m in view.get('models') or [] if m.get('available')]
        saved = [m for m in view.get('selected') or [] if m in available]
        models = [m for m in dict.fromkeys([view.get('currentModel'), *(saved or available)]) if m]
        request['models'] = models[:16]
        policy = copy.deepcopy(view.get('demandPolicy') or {})
        request['demandPolicy'] = {**policy, 'managerStrategy': 1}
    return request


class SetupManager:
    def __init__(self, history, control):
        self.h, self.control = history, control
        self.lock = threading.Lock()
        saved = history.cache(KEY)
        self.state = saved if valid(saved) else None
        self.next_try = 0

    def save(self, state):
        self.h.cache(KEY, state)
        self.state = state

    def chosen_since(self, at):
        """The person made a mode choice in Optimizer after setup (On, Manual, a pick)."""
        chosen = getattr(getattr(self.control, 'o', None), 'chosen_at', None)
        return type(chosen) in (int, float) and chosen > at

    def choose(self, wanted, running, now, again=False):
        """Setup's Agree. Only the first setup counts; a later one changes nothing, except
        `again`: the in-app Darkbloom setup's consent (its own visible, ticked line) replaces
        a choice still waiting ('pending' or 'declined'). A Manager already sent on, or a
        mode the person chose in Optimizer since, stays."""
        with self.lock:
            if self.state is not None and not (
                again and self.state['status'] in ('pending', 'declined')
            ):
                return self.state
            self.next_try = 0
            self.save(
                {
                    'schema': 1,
                    'status': 'pending' if wanted else 'declined',
                    'when': ('now' if running else 'first-serve') if wanted else None,
                    'at': now,
                }
            )
            return self.state

    def status(self):
        """'pending', 'declined', 'sent', 'superseded', or None before any setup chose."""
        with self.lock:
            return self.state['status'] if self.state else None

    def tick(self, now, running, served):
        """Turns the Manager on when due. `running`: Darkbloom runs with a model now;
        `served`: this Mac has been seen serving (started and approved) at least once.
        Returns the saved status."""
        with self.lock:
            state = self.state
            if not state or state['status'] != 'pending':
                return state and state['status']
            if self.chosen_since(state['at']):
                self.save({**state, 'status': 'superseded', 'doneAt': now})
                return 'superseded'
            due = running and (state['when'] == 'now' or served)
            if not due or now < self.next_try:
                return 'pending'
            view = self.control.snapshot()
            automatic = view.get('automatic') or {}
            if automatic.get('mode') == 'on':
                self.save({**state, 'status': 'sent', 'doneAt': now})  # already on
                return 'sent'
            if not automatic.get('canEnable'):
                self.next_try = now + RETRY_SECONDS
                return 'pending'
            request = automatic_request(view, str(uuid.uuid4()))
            try:
                with control_log.by('setup'):
                    self.control.action(request, 'mac')
            except ValueError as error:
                log.info('Setup Manager on: not yet (%s)', error)
                self.next_try = now + RETRY_SECONDS
                return 'pending'
            # Sent through the Optimizer's own path; it shows the result from here on.
            self.save({**state, 'status': 'sent', 'doneAt': now, 'requestId': request['requestId']})
            log.info('Setup Manager on: sent (%s)', state['when'])
            return 'sent'


def running_with_model(provider):
    """Darkbloom runs with a model (the collector's provider snapshot)."""
    return bool(isinstance(provider, dict) and provider.get('online') and provider.get('model'))

