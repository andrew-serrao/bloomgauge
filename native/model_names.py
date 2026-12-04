"""Display names in user text (beta 56 glossary, beta 57 events): one name per model, the app's
lib/model-label.ts (serving_health.label), never a raw id.

Shared by manager.py (decisions, status lines) and optimizer_store.py (every stored event), so it
imports only model_combinations; serving_health is imported lazily, never at import time."""

import re

from model_combinations import members

# A leading "Loading <id>" stays raw: day_detail, guardian_report, guardian_verdict and
# guardian_shadow match on the "Loading " prefix of a 'manager' event.
LOADING_HEAD = re.compile(r'Loading \S+')


def display_names(text, models, catalog=None):
    """User text names each model by its display name (beta 56 glossary: serving_health.label,
    the catalog's display_name, else a short id), never its raw id. `models`: the ids (or pair
    keys) the text may name; the longest first, so one id inside another is never cut.
    Idempotent: a display name is never an id-like word, so a second pass changes nothing."""
    if not isinstance(text, str) or not text:
        return text
    ids = {m for sel in models or () if isinstance(sel, str) for m in members(sel)}
    try:
        from serving_health import label
    except Exception:  # never fails a decision over a name
        return text
    for model in sorted(ids, key=len, reverse=True):
        # Only id-like names (a hyphen, slash or digit, 6+ characters), as lib/model-label.ts
        # labelIds: a short word is never rewritten.
        if not isinstance(model, str) or len(model) < 6 or not re.search(r'[-/\d]', model):
            continue
        try:
            name = label(model, catalog)
        except Exception:
            continue
        if isinstance(name, str) and name and name != model:
            text = re.sub(r'(?<![\w./-])' + re.escape(model) + r'(?![\w-])', name, text)
    return text


def event_text(text, models=(), catalog=None):
    """An event or status sentence with `models` by their display names, a leading
    "Loading <id>" kept raw (LOADING_HEAD). Never raises: the raw text on any error."""
    if not isinstance(text, str) or not text:
        return text
    try:
        head = LOADING_HEAD.match(text)
        head = head.group(0) if head else ''
        return head + display_names(text[len(head):], models, catalog)
    except Exception:
        return text


def catalog_ids(catalog):
    """The model ids in a catalog ([{'id', 'display_name'…}]), or an empty set."""
    try:
        return {r.get('id') for r in catalog or () if isinstance(r, dict)} - {None}
    except Exception:
        return set()
