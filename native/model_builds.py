"""A model this Mac serves that Darkbloom has moved to a newer build.

Darkbloom's public models keep their name when the build behind them changes (gemma-4-26b is
served by gemma-4-26b-qat-4bit since Jun 2026). From provider 0.10.7 (Nov 3 2026) a Mac with a
fixed model list (`enabled_models`, which every `darkbloom start --model` and `darkbloom switch`
writes) no longer follows such a move by itself: it stays on the old build, the newer build gets
that model's requests first, and retiring the old build leaves the Mac with none. Darkbloom's fix
is for the operator to pick the model again; this module only says so.

Read from two public lists the app fetches: /v1/models (public names, every 15 minutes) and the
optimizer's copy of /v1/models/catalog (builds). A public name's build is the one catalog entry
with the same `created` time (checked Nov 10 2026: 12 of 12 public models, gemma-4-26b ->
gemma-4-26b-qat-4bit, the others themselves). Darkbloom does not document that link, so it is
read strictly: no entry or more than one, and nothing is said about that model.

Only model names and times are stored (the cache table). Never recorded as an event or pushed;
never read by the Manager. The same name -> build link also names the paid build missing from a
Manager list (unpaid_builds.paid_swaps, a display only).
"""

import logging, re, sqlite3, threading, time

log = logging.getLogger('bloom.model_builds')

KEY = 'model-builds'
SCHEMA = 1
MODEL_ID = re.compile(r'[A-Za-z0-9][A-Za-z0-9._:/+@-]{0,199}')
MAX_MODELS = 128
MAX_MOVES = 16
MOVE_DAYS = 30
CATALOG_FRESH_SECONDS = 1800  # as model_catalog_watch: the optimizer refreshes it every 5 min
# A list that resolves under half of the public names known before is a partial reply, not news.
PARTIAL_LIST_SHARE = 0.5


def model_id(value):
    return isinstance(value, str) and MODEL_ID.fullmatch(value) is not None


def number(value):
    return (
        value
        if isinstance(value, (int, float)) and not isinstance(value, bool) and value == value
        else None
    )


def public_builds(models, catalog):
    """{public name: build id} from a /v1/models reply and the catalog's model list. A name is
    left out unless exactly one active catalog entry has its `created` time."""
    rows = models.get('data') if isinstance(models, dict) else None
    if not isinstance(rows, list) or not isinstance(catalog, list):
        return {}
    by_created = {}
    for c in catalog:
        if not isinstance(c, dict) or not model_id(c.get('id')) or c.get('active') is False:
            continue
        created = number(c.get('created'))
        if created is not None:
            by_created.setdefault(created, []).append(c['id'])
    out = {}
    for r in rows[:MAX_MODELS]:
        if not isinstance(r, dict) or not model_id(r.get('id')):
            continue
        builds = by_created.get(number(r.get('created')), [])
        if len(builds) == 1:
            out[r['id']] = builds[0]
    return out


class ModelBuildWatch:
    def __init__(self, history, catalog=None):
        """catalog() -> (the optimizer's catalog list, when it was fetched)."""
        self.h = history
        self.catalog = catalog
        self.lock = threading.RLock()
        self.state = self._load()

    def _load(self):
        saved = self.h.cache(KEY)
        state = {'schema': SCHEMA, 'since': None, 'builds': {}, 'moves': []}
        if isinstance(saved, dict) and saved.get('schema') == SCHEMA:
            state['since'] = number(saved.get('since'))
            builds = saved.get('builds') if isinstance(saved.get('builds'), dict) else {}
            state['builds'] = {
                p: b for p, b in list(builds.items())[:MAX_MODELS] if model_id(p) and model_id(b)
            }
            for m in (saved.get('moves') or [])[-MAX_MOVES:]:
                if (
                    isinstance(m, dict)
                    and number(m.get('at')) is not None
                    and all(model_id(m.get(k)) for k in ('model', 'from', 'to'))
                ):
                    state['moves'].append({k: m[k] for k in ('at', 'model', 'from', 'to')})
        return state

    def _save(self):
        try:
            self.h.cache(KEY, self.state)
        except sqlite3.Error:
            log.exception('Could not save the model build state')

    def on_network(self, key, data, at):
        """Network.listeners hook: the /v1/models fetch."""
        if key != 'models' or self.catalog is None:
            return
        try:
            catalog, fetched = self.catalog()
        except Exception:
            return
        if number(fetched) is None or not 0 <= at - fetched <= CATALOG_FRESH_SECONDS:
            return
        now = public_builds(data, catalog)
        with self.lock:
            known = self.state['builds']
            if not now or len(set(now) & set(known)) < len(known) * PARTIAL_LIST_SHARE:
                return
            moves = self.state['moves']
            for public, build in now.items():
                before = known.get(public)
                if before is not None and before != build:
                    moves.append({'at': at, 'model': public, 'from': before, 'to': build})
                    log.info('Model build moved: %s %s -> %s', public, before, build)
            changed = now != {p: known.get(p) for p in now} or self.state['since'] is None
            known.update(now)
            self.state['moves'] = [m for m in moves if at - m['at'] <= MOVE_DAYS * 86400][
                -MAX_MOVES:
            ]
            if self.state['since'] is None:
                self.state['since'] = at
            if changed:
                self._save()

    def public(self):
        """{public model name: the build it stands for now}, a copy (unpaid_builds.paid_swaps)."""
        with self.lock:
            return dict(self.state['builds'])

    def items(self, offered, now=None):
        """Network news items (kind 'moved') for builds this Mac offers that their public model
        no longer uses, while this Mac does not offer the build it uses now. `model` is the build
        here, `to` the build to move to."""
        now = time.time() if now is None else now
        offered = {m for m in offered or () if isinstance(m, str)}
        with self.lock:
            builds = dict(self.state['builds'])
            moves = list(self.state['moves'])
            since = self.state['since']
        out = {}
        for m in moves:
            if (
                now - m['at'] <= MOVE_DAYS * 86400
                and builds.get(m['model']) == m['to']
                and m['from'] in offered
                and m['to'] not in offered
            ):
                out[m['from']] = {'at': m['at'], 'to': m['to']}
        # A move from before this watch began: the Mac offers the public name itself as a build
        # (the build the name had first) and the name now stands for another one.
        for public, build in builds.items():
            if (
                public != build
                and public in offered
                and build not in offered
                and public not in out
                and since is not None
            ):
                out[public] = {'at': since, 'to': build}
        return [
            {
                'at': v['at'],
                'kind': 'moved',
                'model': model,
                'to': v['to'],
                'here': 'offered',
                'current': True,
            }
            for model, v in out.items()
        ]
