"""Shared demand test fixtures: a fixed clock, paid-rate summaries, candidate rows and a
demand_optimizer.view() display decision for a Mac serving 'a' with 'b' as the other model.

No strategy here: the Manager decides every move (test_manager*.py). Replaces the helpers the
demand-following tests used to share (test_demand_optimizer, beta 58)."""

from datetime import datetime

from demand_optimizer import policy, view

NOW = datetime(2026, 9, 14, 12, 0).timestamp()


def minutes(rate, start, count=360):
    return [{'at': start + i * 60, 'seconds': 60, 'usd': rate / 60} for i in range(count)]


def summary(rate):
    return {
        'rate': rate,
        'lower': max(0, rate * 0.85),
        'upper': max(0, rate * 1.15),
        'hours': 30,
        'days': 4,
        'blocks': 30,
        'scope': 'weekday_time',
        'forecastUsable': True,
    }


def candidate(model):
    return {
        'id': model,
        'selected': True,
        'available': True,
        'evidence': {'eligible': True},
        'loadBudget': {'afterUnloadGB': 40, 'requiredGB': 30},
        'signal': {
            'status': 'spike',
            'load': 10,
            'pressure': 2,
            'coverage': 1,
            'observedAt': NOW - 30,
            'loadRatio': 3,
            'pressureRatio': 3,
        },
    }


def decision(old=0.15, new=0.5, changes=None, events=None, runs=None):
    """view() with 'a' serving at `old` $/h and 'b' paying `new` $/h here."""
    rows = [candidate('a'), {**candidate('b'), **(changes or {})}]
    return view(
        rows, 'a', {'a': summary(old), 'b': summary(new)}, events or [], runs or [], policy(), NOW
    )
