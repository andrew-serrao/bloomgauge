"""BloomGauge for your own agent: an MCP server over stdio (Claude Code, Claude Desktop, Cursor
and others). It asks this Mac's running BloomGauge (127.0.0.1, the dashboard port) for the same
figures the window shows, and sends nothing off the Mac. What an agent does with the answers
is up to the agent and its own AI provider.

Reads are GETs to a fixed list of routes (ROUTES). Changes are the owner's phone's few
(WRITES: the Manager on or off, run Recommended, choose a model, a normal Darkbloom restart),
only once More › Settings › Let your agent make changes is on: the app then keeps a key file
(agent_access.py) this server reads and sends as X-Bloom-Agent. The app checks the key, its
own limits and every check the window's request gets, and writes each change to the Activity
log as your agent's.

Run with the app's own runtime, no install needed:
  /Applications/BloomGauge.app/Contents/Resources/python/bin/python3 -I -B \
      /Applications/BloomGauge.app/Contents/Resources/agent_mcp.py
BLOOMGAUGE_PORT overrides the dashboard port (8765)."""

import json
import os
import sys
import time
import urllib.error
import urllib.request
import uuid
from urllib.parse import urlencode

NAME = 'bloomgauge'
VERSION = '2'
PROTOCOLS = ('2025-06-18', '2025-03-26', '2024-11-05')
DEFAULT_PORT = 8765
TIMEOUT = 25
MAX_TEXT = 60000  # characters per answer; agents pay for every one

# Every route a tool may read. GET only; nothing here writes.
ROUTES = frozenset(
    {
        '/api/menubar',
        '/api/machines/summary',
        '/api/model-control',
        '/api/model-insights',
        '/api/optimizer/control',
        '/api/earnings-daily',
        '/api/network/board',
        '/api/network/model-facts',
        '/api/activity/log',
        '/api/notifications',
        '/api/demand-alerts',
        '/api/agent-access',
    }
)
# Every route a tool may change, with its X-Bloom-Action, and the actions it may send there.
# The app holds its own, same list (agent_access.ALLOWED) and refuses anything else.
WRITES = {
    '/api/optimizer/control': (
        'optimizer',
        frozenset({'set-automatic', 'follow-recommended', 'restart-darkbloom'}),
    ),
    '/api/model-control': ('manual-model', frozenset({'select'})),
}
TURN_ON = (
    'Agents are off in BloomGauge on this Mac. To let your agent make changes, turn on '
    'More › Settings › General › Let your agent make changes in the BloomGauge window.'
)


class Unavailable(Exception):
    """BloomGauge is not running, or answered with an error."""


def port():
    try:
        value = int(os.environ.get('BLOOMGAUGE_PORT', DEFAULT_PORT))
    except ValueError:
        return DEFAULT_PORT
    return value if 0 < value < 65536 else DEFAULT_PORT


def get(path, params=None):
    if path not in ROUTES:
        raise ValueError(f'{path} is not a route this server reads.')
    url = f'http://127.0.0.1:{port()}{path}'
    if params:
        url += '?' + urlencode(params, doseq=True)
    request = urllib.request.Request(url, headers={'Accept': 'application/json'}, method='GET')
    return send(request, path)


def agent_key():
    """The key the app keeps in its data folder while Let your agent make changes is on, else
    None (agents are off)."""
    where = get('/api/agent-access')
    if not where.get('enabled') or not isinstance(where.get('keyPath'), str):
        return None
    try:
        with open(where['keyPath'], encoding='utf-8') as f:
            key = f.read().strip()
    except OSError:
        return None
    return key or None


def post(path, body):
    if path not in WRITES or body.get('action') not in WRITES[path][1]:
        raise ValueError(f'{path} {body.get("action")} is not a change this server makes.')
    key = agent_key()
    if key is None:
        raise Unavailable(TURN_ON)
    request = urllib.request.Request(
        f'http://127.0.0.1:{port()}{path}',
        data=json.dumps(body).encode(),
        headers={
            'Accept': 'application/json',
            'Content-Type': 'application/json',
            'X-Bloom-Action': WRITES[path][0],
            'X-Bloom-Agent': key,
        },
        method='POST',
    )
    return send(request, path)


def send(request, path):
    # No proxy: the request must stay on this Mac.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(request, timeout=TIMEOUT) as response:
            return json.loads(response.read())
    except urllib.error.HTTPError as error:
        try:
            answer = json.loads(error.read())
            detail = answer.get('error')
        except (ValueError, AttributeError):
            answer, detail = {}, None
        if request.get_method() == 'POST' and answer.get('status') == 'session':
            raise Unavailable(TURN_ON) from None  # the key is gone or was turned off
        raise Unavailable(detail or f'BloomGauge answered {error.code} for {path}.') from None
    except (urllib.error.URLError, OSError) as error:
        raise Unavailable(
            'BloomGauge is not answering on this Mac. Open the BloomGauge app and try again.'
        ) from error


def local_timezone():
    """The Mac's IANA zone name (model-insights needs one), else UTC."""
    zone = os.environ.get('TZ', '').lstrip(':')
    if zone and '/' in zone:
        return zone
    try:
        target = os.path.realpath('/etc/localtime')
        if 'zoneinfo/' in target:
            return target.split('zoneinfo/', 1)[1]
    except OSError:
        pass
    return 'UTC'


def status(_args):
    state = get('/api/menubar')
    # Whether this agent may make changes, so it needn't try one to find out (#9).
    on = get('/api/agent-access').get('enabled')
    return {**state, 'agentChanges': bool(on)} if isinstance(state, dict) else state


def this_mac(_args):
    return get('/api/machines/summary')


def manager(_args):
    return {'models': get('/api/model-control'), 'automatic': get('/api/optimizer/control')}


def expected_pay(args):
    """The app's one expected $/h per model (native/expected_pay.py), with its source tag."""
    wanted = args.get('models')
    if wanted is None:
        listed = get('/api/model-control').get('models') or []
        wanted = [m['id'] for m in listed if isinstance(m, dict) and m.get('id')]
    if not isinstance(wanted, list) or not all(isinstance(m, str) for m in wanted):
        raise ValueError('models must be a list of model IDs.')
    wanted = list(dict.fromkeys(wanted))[:32]
    if not wanted:
        return {'models': [], 'note': 'No models are listed on this Mac yet.'}
    for attempt in range(3):
        try:
            return get('/api/model-insights', {'timezone': local_timezone(), 'model': wanted})
        except Unavailable:
            # The Mac answers "already refreshing" while it computes; the window retries too.
            if attempt == 2:
                raise
            time.sleep(5)


def earnings(args):
    days = args.get('days', 7)
    if not isinstance(days, int) or isinstance(days, bool) or not 1 <= days <= 90:
        raise ValueError('days must be a whole number from 1 to 90.')
    now = time.time()
    # Days are this Mac's own days, as in the window (not UTC days).
    return get(
        '/api/earnings-daily',
        {'from': now - days * 86400, 'to': now, 'timezone': local_timezone()},
    )


def network(_args):
    return {'prices': get('/api/network/board'), 'models': get('/api/network/model-facts')}


def activity(args):
    limit = args.get('limit', 50)
    if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 200:
        raise ValueError('limit must be a whole number from 1 to 200.')
    params = {'limit': limit}
    if isinstance(args.get('kind'), str) and args['kind']:
        params['kind'] = args['kind']
    return get('/api/activity/log', params)


def alerts(_args):
    return {'alerts': get('/api/notifications'), 'demand': get('/api/demand-alerts')}


def sandbox(_args):
    return get('/api/sandbox')


def request_id():
    return str(uuid.uuid4())


def set_manager(args):
    """The Manager on or off, as the window's switch sends it (lib/optimizer-control.ts
    automaticRequest)."""
    on = args.get('on')
    if type(on) is not bool:
        raise ValueError('on must be true or false.')
    state = get('/api/optimizer/control')
    body = {
        'action': 'set-automatic',
        'enabled': on,
        'requestId': request_id(),
        'expectedControl': state.get('controlVersion') or '',
    }
    if on and state.get('providerVersion'):
        body['expectedProvider'] = state['providerVersion']
    if on and state.get('firstPlan'):
        available = [
            m['id'] for m in state.get('models') or [] if isinstance(m, dict) and m.get('available')
        ]
        saved = [m for m in state.get('selected') or [] if m in available]
        models = [state.get('currentModel'), *(saved or available)]
        body['models'] = [m for m in dict.fromkeys(models) if m][:16]
        body['demandPolicy'] = dict(state.get('demandPolicy') or {})
    return post('/api/optimizer/control', body)


def run_recommended(_args):
    state = get('/api/optimizer/control')
    return post(
        '/api/optimizer/control',
        {
            'action': 'follow-recommended',
            'requestId': request_id(),
            'expectedControl': state.get('controlVersion') or '',
            'on': True,
        },
    )


def pick_model(args):
    """Your own pick, as the window's Run sends it (lib/manual-control.ts manualRequest)."""
    model = args.get('model')
    if not isinstance(model, str) or not model:
        raise ValueError('model must be a model ID from get_manager.')
    hours = args.get('trial_hours')
    if hours is not None and (type(hours) is not int or hours not in (0, 1, 2, 4)):
        raise ValueError('trial_hours must be 1, 2 or 4, or 0 for until you stop it.')
    state = get('/api/model-control')
    row = next(
        (m for m in state.get('models') or [] if isinstance(m, dict) and m.get('id') == model),
        None,
    )
    if row is None:
        raise ValueError(f'{model} is not a model this Mac can serve. See get_manager.')
    body = {
        'action': 'select',
        'requestId': request_id(),
        'model': model,
        'expectedProvider': (state.get('providerControl') or {}).get('version') or '',
        'expectedSession': state.get('session'),
        'verifyRuntime': bool(row.get('requiresRuntimeVerification')),
    }
    if hours:
        # 0 means keep it, as the schema says: a plain pick. Sent as trialHours 0 it was a trial
        # until stopped, which BloomGauge refuses while Darkbloom serves several models (#9).
        body['trialHours'] = hours
    if row.get('memoryShortOnly') and not row.get('canSwitch'):
        body['memoryOverride'] = True
    return post('/api/model-control', body)


def restart_darkbloom(_args):
    model = get('/api/optimizer/control').get('currentModel')
    if not isinstance(model, str) or not model:
        raise ValueError('Darkbloom is not serving a model, so there is nothing to restart.')
    return post(
        '/api/optimizer/control',
        {'action': 'restart-darkbloom', 'requestId': request_id(), 'model': model},
    )


NONE = {'type': 'object', 'properties': {}, 'additionalProperties': False}
CHANGE = ' Needs More › Settings › Let your agent make changes on in BloomGauge.'
TOOLS = [
    (
        'get_status',
        (
            'At a glance: what this Mac is serving, whether it is earning, and recent pay, as the '
            'BloomGauge menu bar shows it, and whether agentChanges (More › Settings › Let your agent '
            'make changes) is on.'
        ),
        NONE,
        status,
    ),
    (
        'get_this_mac',
        "This Mac's chip, memory, Darkbloom state and serving health.",
        NONE,
        this_mac,
    ),
    (
        'get_expected_pay',
        (
            'Expected pay per hour for each model right now: the one figure BloomGauge shows for '
            'each model, with the source of each estimate. An estimate, not a promise.'
        ),
        {
            'type': 'object',
            'properties': {
                'models': {
                    'type': 'array',
                    'items': {'type': 'string'},
                    'description': 'Model IDs; leave out for every model this Mac can serve.',
                }
            },
            'additionalProperties': False,
        },
        expected_pay,
    ),
    (
        'get_manager',
        (
            "The Manager's state: mode, the model being served, the Recommended pick, any "
            'switch in progress, and the models this Mac can serve.'
        ),
        NONE,
        manager,
    ),
    (
        'get_earnings',
        "This Mac's earnings per day.",
        {
            'type': 'object',
            'properties': {'days': {'type': 'integer', 'minimum': 1, 'maximum': 90, 'default': 7}},
            'additionalProperties': False,
        },
        earnings,
    ),
    (
        'get_network',
        (
            "The Darkbloom network: each model's price per token and its last day of demand "
            '(requests, tokens, machines busy, turned away). Public figures.'
        ),
        NONE,
        network,
    ),
    (
        'get_activity_log',
        "This Mac's Activity log, newest first: switches, restarts, pay confirmations, errors.",
        {
            'type': 'object',
            'properties': {
                'limit': {'type': 'integer', 'minimum': 1, 'maximum': 200, 'default': 50},
                'kind': {'type': 'string', 'description': 'Only this kind of event.'},
            },
            'additionalProperties': False,
        },
        activity,
    ),
    (
        'get_alerts',
        'Current BloomGauge alerts and demand alerts for this Mac.',
        NONE,
        alerts,
    ),
    (
        'get_sandbox',
        (
            'The Darkbloom Sandbox on this Mac: whether it is ready, running or paused, its job '
            'slots, any stuck slot, whether it repairs itself, and its recent pay. Read only: '
            'pausing, repairing and changing slots are done in the BloomGauge window.'
        ),
        NONE,
        sandbox,
    ),
]
# Changes: (name, description, schema, fn), each one a change the owner's phone can make.
CHANGES = [
    (
        'set_manager',
        (
            'Turn the Manager on (it picks and switches models for pay) or off (Manual: this Mac '
            'keeps the model it runs). Same as the Manager switch in the window.' + CHANGE
        ),
        {
            'type': 'object',
            'properties': {'on': {'type': 'boolean'}},
            'required': ['on'],
            'additionalProperties': False,
        },
        set_manager,
    ),
    (
        'run_recommended',
        (
            "Manager: run the Recommended model instead of your own pick. Check get_manager's "
            'Recommended pick first. A switch restarts Darkbloom (about 2 minutes unpaid).' + CHANGE
        ),
        NONE,
        run_recommended,
    ),
    (
        'pick_model',
        (
            'Switch this Mac to a model of your choosing (your own pick), optionally as a trial '
            'that goes back after trial_hours. Restarts Darkbloom (about 2 minutes unpaid); '
            'BloomGauge goes back to the model that was running if it cannot load. At most 2 '
            'switches or restarts an hour.' + CHANGE
        ),
        {
            'type': 'object',
            'properties': {
                'model': {'type': 'string', 'description': 'A model ID from get_manager.'},
                'trial_hours': {
                    'type': 'integer',
                    'enum': [0, 1, 2, 4],
                    'description': (
                        'Try it for 1, 2 or 4 hours (not while Darkbloom serves several models); 0 or '
                        'leave out to keep it.'
                    ),
                },
            },
            'required': ['model'],
            'additionalProperties': False,
        },
        pick_model,
    ),
    (
        'restart_darkbloom',
        (
            'Ask for a normal Darkbloom restart of the model it serves, through the same restart '
            'budget and checks as "Restart Darkbloom" in the window; it may say not now. About 2 '
            'minutes unpaid. At most 2 switches or restarts an hour.' + CHANGE
        ),
        NONE,
        restart_darkbloom,
    ),
]
BY_NAME = {name: run for name, _, _, run in TOOLS + CHANGES}


def text(data):
    body = json.dumps(data, separators=(',', ':'), allow_nan=False)
    if len(body) > MAX_TEXT:
        body = body[:MAX_TEXT] + f'… [cut at {MAX_TEXT} characters]'
    return body


def call(params):
    name = params.get('name')
    args = params.get('arguments') or {}
    if name not in BY_NAME or not isinstance(args, dict):
        return {'content': [{'type': 'text', 'text': f'Unknown tool: {name}'}], 'isError': True}
    try:
        data = BY_NAME[name](args)
    except (Unavailable, ValueError) as error:
        return {'content': [{'type': 'text', 'text': str(error)}], 'isError': True}
    return {'content': [{'type': 'text', 'text': text(data)}]}


def answer(message):
    """One JSON-RPC message in, its reply out (None for notifications)."""
    if not isinstance(message, dict):
        return error_reply(None, -32600, 'Invalid request.')
    method, ident = message.get('method'), message.get('id')
    if 'id' not in message:
        return None  # notifications/initialized and the like
    params = message.get('params') or {}
    if method == 'initialize':
        asked = params.get('protocolVersion')
        return reply(
            ident,
            {
                'protocolVersion': asked if asked in PROTOCOLS else PROTOCOLS[0],
                'capabilities': {'tools': {'listChanged': False}},
                'serverInfo': {'name': NAME, 'version': VERSION},
                'instructions': (
                    "This Mac's BloomGauge app. Expected pay is an estimate; each one says its "
                    'source, and a Rough one is a guess. Changes (set_manager, run_recommended, '
                    'pick_model, restart_darkbloom) need More › Settings › Let your agent '
                    'make changes on, cost about 2 '
                    'unpaid minutes when Darkbloom restarts, and are limited to 2 switches or '
                    'restarts an hour. Ask the owner before switching unless they told you to.'
                ),
            },
        )
    if method == 'ping':
        return reply(ident, {})
    if method == 'tools/list':
        return reply(
            ident,
            {
                'tools': [
                    {
                        'name': name,
                        'description': description,
                        'inputSchema': schema,
                        'annotations': {'readOnlyHint': True, 'openWorldHint': False},
                    }
                    for name, description, schema, _ in TOOLS
                ]
                + [
                    {
                        'name': name,
                        'description': description,
                        'inputSchema': schema,
                        'annotations': {
                            'readOnlyHint': False,
                            'destructiveHint': False,
                            'idempotentHint': False,
                            'openWorldHint': False,
                        },
                    }
                    for name, description, schema, _ in CHANGES
                ]
            },
        )
    if method == 'tools/call':
        return reply(ident, call(params))
    return error_reply(ident, -32601, f'Method not found: {method}')


def reply(ident, result):
    return {'jsonrpc': '2.0', 'id': ident, 'result': result}


def error_reply(ident, code, message):
    return {'jsonrpc': '2.0', 'id': ident, 'error': {'code': code, 'message': message}}


def main(stdin=sys.stdin, stdout=sys.stdout):
    for line in stdin:
        if not line.strip():
            continue
        try:
            message = json.loads(line)
        except ValueError:
            out = error_reply(None, -32700, 'Parse error.')
        else:
            out = answer(message)
        if out is not None:
            stdout.write(json.dumps(out) + '\n')
            stdout.flush()


if __name__ == '__main__':
    main()
