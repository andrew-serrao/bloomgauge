"""What kind of pay one Darkbloom earnings row is (Sandbox-safe, Oct 30 2026).

Darkbloom's earnings list held two kinds of row until now: a paid job (its `model` is the model
that served it) and the base reward (`model` 'base_reward', account-wide). The app reads every
other `model` as a job on that model, in about thirty places (`model!='base_reward'`).

Darkbloom Sandbox (live Oct 30, docs/provider/sandboxes.md) pays each CI job its price minus a 10%
fee into the same balance, and Darkbloom also funds referral rewards there
(docs/architecture/billing.md, `referral_reward`). How those rows look in the earnings list is not
documented yet. A row like that read as a job would put money on a model that never earned it,
count jobs that never ran, and feed both into the Manager's estimates; a row with no `model` at
all failed the whole poll (live_earnings.credit_rows), so the earnings stopped updating.

So the collector sorts each row here before anything is saved: jobs and base rewards go on to the
ledgers as before, and everything else is kept apart (optimizer_store.other_credits), shown as its
own line in Today and never read as a model. Pure."""

import math

BASE = 'base_reward'
SANDBOX = 'sandbox'
OTHER = 'other'
# Where a row may say what it is beside `model`. Only 'sandbox' and 'reward' in them are read: a
# job row's own fields are not documented, so nothing else here may turn a job into something else.
KIND_FIELDS = ('kind', 'type', 'source', 'category', 'reason', 'earning_type')
LABELS = {SANDBOX: 'Sandbox job', OTHER: 'Other Darkbloom pay'}


def _words(x):
    out = []
    for key in KIND_FIELDS:
        value = x.get(key)
        if isinstance(value, str) and value.strip():
            out.append(value.strip().lower())
    return out


def kind_of(x):
    """'job', 'base', 'sandbox' or 'other' for one raw earnings entry (a dict)."""
    model = x.get('model', 'Unknown')
    words = _words(x)
    named = model.lower() if isinstance(model, str) else ''
    if model == BASE:
        return 'base'
    if 'sandbox' in named or any('sandbox' in w for w in words):
        return SANDBOX
    if not isinstance(model, str) or not model.strip():
        return OTHER
    if named.endswith('_reward') or any(w.endswith('reward') for w in words):
        return OTHER  # referral and other rewards: money, but no model earned it
    return 'job'


def split(entries):
    """(ledger, extras): the entries the credit ledgers keep (jobs and base rewards), and the rest.
    A list that is not a list is passed on whole, for credit_rows to refuse as before."""
    if not isinstance(entries, list):
        return entries, []
    ledger, extras = [], []
    for x in entries:
        if isinstance(x, dict) and kind_of(x) in (SANDBOX, OTHER):
            extras.append(x)
        else:
            ledger.append(x)
    return ledger, extras


def extra_rows(entries, epoch):
    """The kept-apart entries as rows ({'id', 'at', 'microUsd', 'kind', 'label', '_provider'}),
    validated as credit_rows does (integer ids and micro-dollars); an entry that fails is dropped,
    never the poll. `epoch` reads `created_at`."""
    rows = {}
    for x in entries:
        try:
            ident, micro = x.get('id'), x.get('amount_micro_usd')
            if type(ident) is not int or not 0 <= ident <= 9007199254740991:
                continue
            if type(micro) is not int or abs(micro) > 9007199254740991:
                continue
            at = epoch(x['created_at'])
            if not math.isfinite(at):
                continue
        except Exception:
            continue
        kind = kind_of(x)
        provider = x.get('provider_id', '')
        rows[ident] = {
            'id': ident,
            'at': at,
            'microUsd': micro,
            'kind': kind,
            'label': LABELS.get(kind, LABELS[OTHER]),
            '_provider': provider if isinstance(provider, str) else '',
        }
    return list(rows.values())


def shown_model(x):
    """What a recent-payouts row says in place of a model: the model for a job or a base reward,
    else the kind's words ('Sandbox job')."""
    kind = kind_of(x)
    if kind in (SANDBOX, OTHER):
        return LABELS[kind]
    return x.get('model', 'Unknown')
