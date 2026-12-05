"""Exact serving-set identities and two-model memory budgets."""

import json, math, pathlib, re, time

PREFIX = '@combo:'
# Darkbloom's `[provider] memory_reserve_gb` default (ProviderSettings.memoryReserveGB).
DEFAULT_RESERVE_GB = 4
# Launch-agent variables that change Darkbloom's load admission in a way BloomGauge doesn't
# model: the memory cap fraction and a raised activation reserve (UnifiedMemoryCap
# resolvedCapFraction / resolvedActivationReserveBytes). The installer's other pass-throughs
# (drain, prefix cache, MLX cache and memory guard, KV backend, MTP, prefill) and MLX_/METAL_
# variables don't enter the load gate.
ADMISSION_ENV = ('DARKBLOOM_MEM_CAP_FRACTION', 'DARKBLOOM_ACTIVATION_RESERVE_GB')
# provider.toml without `--config` (ConfigManager.defaultConfigPath). Up to Darkbloom 0.9.10
# the first of these that exists, else the first; from 0.9.11 only the first (no fallback to
# the legacy locations, no copy from them).
CONFIG_PATHS = (
    '.config/darkbloom/provider.toml',
    'Library/Application Support/darkbloom/provider.toml',
    '.config/eigeninference/provider.toml',
    'Library/Application Support/eigeninference/provider.toml',
)
CANONICAL_CONFIG_VERSION = (0, 9, 11)


def members(selection):
    if not isinstance(selection, str) or not selection:
        return []
    if not selection.startswith(PREFIX):
        return [selection]
    try:
        values = json.loads(selection[len(PREFIX) :])
        if (
            isinstance(values, list)
            and len(values) == 2
            and all(isinstance(v, str) and v and not v.startswith(PREFIX) for v in values)
            and len(set(values)) == 2
        ):
            return sorted(values)
    except (ValueError, TypeError):
        pass
    return []


def selection_key(models):
    if (
        not isinstance(models, list)
        or not 1 <= len(models) <= 2
        or any(not isinstance(v, str) or not v or v.startswith(PREFIX) for v in models)
        or len(set(models)) != len(models)
    ):
        return None
    return (
        models[0]
        if len(models) == 1
        else PREFIX + json.dumps(sorted(models), separators=(',', ':'))
    )


def same_selection(raw, selection):
    return bool(selection and selection_key(raw.get('advertised_models')) == selection)


def selection_label(selection):
    return ' + '.join(members(selection)) or 'Unknown selection'


def provider_room(capacity, total, reserve, resident, gpu_cache):
    """The room after unloading by Darkbloom's own load-admission figures (daemon-state
    `capacity`), in GB on the same footing as a budget's afterUnloadGB (the load reserve
    included), or None when there is none to read: an older provider without those figures, a
    load under way (`load_transition_active`, whose figures are mid-change) or odd figures.
    None leaves BloomGauge's estimate alone, as before these figures were read, so a stuck or
    odd reading can never strand a restore.

    `load_usable_gb` is room beside the serving model after Darkbloom's reserve (below zero when
    it is over-committed); a switch unloads that model, so its measured active and cache GPU
    memory come back. When usable room is missing, `free_for_load_gb + load_headroom_gb` is
    Darkbloom's own equivalent. Never below zero nor more than physical memory less the reserve
    (PR #10, tested on a 256 GB Mac)."""
    if not isinstance(capacity, dict) or capacity.get('load_transition_active') is True:
        return None
    if not all(finite(v) and v >= 0 for v in (total, reserve, resident, gpu_cache)):
        return None
    usable = capacity.get('load_usable_gb')
    free = capacity.get('free_for_load_gb')
    headroom = capacity.get('load_headroom_gb')
    active = capacity.get('gpu_memory_active_gb')
    cache = capacity.get('gpu_memory_cache_gb')
    active = active if finite(active) and active >= 0 else resident
    cache = cache if finite(cache) and cache >= 0 else gpu_cache
    if finite(usable):
        room = usable + active + cache
    elif finite(free) and free >= 0 and finite(headroom) and headroom >= 0:
        room = free + headroom
    else:
        return None
    return max(0, min(room, total - reserve)) + reserve


def constrain(budget, capacity, total, resident, gpu_cache):
    """`budget` with Darkbloom's own room (provider_room) when it reports one: the smaller of
    the two counts, so its figures can only make a load wait, never admit one BloomGauge's
    estimate refuses (a stale or differently timed snapshot must not authorize a load).
    requiredGB is left as it is; without a room to read the budget is unchanged."""
    if budget is None:
        return None
    room = provider_room(capacity, total, budget.get('reserveGB'), resident, gpu_cache)
    if room is None:
        return budget
    return {
        **budget,
        'afterUnloadGB': min(budget['afterUnloadGB'], room),
        'providerAfterUnloadGB': room,
        'estimatedAfterUnloadGB': budget['afterUnloadGB'],
    }


def finite(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def pair_budget(
    hardware,
    provider,
    models,
    weights,
    gpu_cache=0,
    config_reserve=DEFAULT_RESERVE_GB,
    capacity=None,
):
    """The load budget for a pair (Optimizer.selection_budget, admission). `capacity`:
    daemon-state's, which can only lower the room (constrain); None keeps the estimate alone."""
    total = hardware.get('memoryTotalGB')
    available = hardware.get('memoryAvailableGB')
    resident = provider.get('memoryGB')
    values = [total, available, resident, gpu_cache, *weights]
    if (
        len(models) != 2
        or len(weights) != 2
        or any(
            not isinstance(v, (int, float)) or isinstance(v, bool) or not math.isfinite(v) or v < 0
            for v in values
        )
    ):
        return None
    # v0.9 reserves activation space for the largest serving-model floor.
    # Add one GB KV per member, exceeding upstream's shared 1GB load minimum.
    # UnifiedMemoryCap.loadReserveBytes: memory_reserve_gb, but at least what the 90% cap
    # (with its 2 GiB floor) leaves the OS.
    reserve = max(config_reserve, total * 0.1, 2)
    activation = max(3.5 if m == 'gpt-oss-20b' else 5.5 for m in models)
    budget = {
        'afterUnloadGB': min(total, available + resident + gpu_cache),
        'requiredGB': sum(weights) + reserve + activation + len(models),
        'reserveGB': reserve,
        'weightsGB': sum(weights),
    }
    return constrain(budget, capacity, total, resident, gpu_cache)


def provider_version(home):
    """(major, minor, patch) of the provider that last wrote daemon-state.json, else None."""
    state = pathlib.Path(home) / '.darkbloom/daemon-state.json'
    try:
        match = re.match(r'(\d+)\.(\d+)\.(\d+)', json.loads(state.read_text())['version'])
    except (OSError, ValueError, TypeError, KeyError, IndexError):
        return None
    return tuple(int(v) for v in match.groups()) if match else None


def daemon_config_path(home):
    """The provider.toml the running daemon loaded, as Darkbloom 0.9.11+ writes it into
    daemon-state.json (`config_path`); None when absent, odd or no longer there."""
    try:
        state = json.loads((pathlib.Path(home) / '.darkbloom/daemon-state.json').read_text())
    except (OSError, ValueError):
        return None
    if not isinstance(state, dict):
        return None
    # daemon-state outlives the daemon; a foreground `serve --config X` also rewrites it.
    # Trust the path only from a daemon writing now.
    written = state.get('written_at')
    if not isinstance(written, (int, float)) or not -5 < time.time() - written < 120:
        return None
    path = state.get('config_path')
    if not isinstance(path, str) or not path.startswith('/') or not path.endswith('.toml'):
        return None
    path = pathlib.Path(path)
    return path if path.is_file() else None


def default_config_path(home):
    """The provider.toml Darkbloom reads without `--config`: the one the running daemon says
    it loaded, else see CONFIG_PATHS. Only when the canonical file is missing does the
    version matter; an unknown version keeps the older fallback."""
    reported = daemon_config_path(home)
    if reported is not None:
        return reported
    candidates = [pathlib.Path(home) / suffix for suffix in CONFIG_PATHS]
    if candidates[0].exists():
        return candidates[0]
    version = provider_version(home)
    if version is not None and version >= CANONICAL_CONFIG_VERSION:
        return candidates[0]
    return next((p for p in candidates if p.exists()), candidates[0])


def provider_settings(home, options):
    """What the load gate uses from provider.toml, never rewriting it: (settings, error).

    settings: {'reserveGB': `[provider] memory_reserve_gb` (Darkbloom's default 4 when
    absent or unreadable), 'memoryError': a memory setting BloomGauge can't model,
    'slotsError': why a pair can't be served}, each None when fine. error: why the file
    can't be read reliably.
    """
    settings = {'reserveGB': DEFAULT_RESERVE_GB, 'memoryError': None, 'slotsError': None}
    paths = [options[i + 1] for i, v in enumerate(options[:-1]) if v in ('--config', '-c')]
    if len(paths) > 1:
        return settings, 'Multiple custom configs need review before pair testing.'
    path = pathlib.Path(paths[0]).expanduser() if paths else default_config_path(home)
    if not path.is_absolute():
        return settings, 'Use an absolute provider config path before pair testing.'
    if not path.exists():
        return settings, 'The custom provider config is unavailable.' if paths else None
    try:
        text = path.read_text()
    except OSError:
        return settings, 'The provider config could not be checked.'
    section = ''
    reserve = None
    for line in text.splitlines():
        line = line.split('#', 1)[0].strip()
        if not line:
            continue
        if line.startswith('['):
            section = line[1:-1].strip()
            continue
        if '=' not in line:
            continue
        key, value = (part.strip() for part in line.split('=', 1))
        if value.startswith('{'):
            return settings, 'Inline provider config tables need review before pair testing.'
        if '\\' in key:
            return settings, 'Escaped provider config keys need review before pair testing.'
        parts = [part.strip().strip('"\'') for part in key.split('.')]
        key = parts[-1]
        key_section = '.'.join(([section.strip('"\'')] if section else []) + parts[:-1])
        if 'memory' in key or any(w in key for w in ('activation_reserve', 'kv_reserve')):
            # Darkbloom reads a whole number of GB (UInt64) from [provider] only.
            if (
                key_section == 'provider'
                and key == 'memory_reserve_gb'
                and re.fullmatch(r'[0-9]{1,6}', value)
                and reserve is None
            ):
                reserve = int(value)
                continue
            settings['memoryError'] = settings['memoryError'] or (
                'provider.toml sets %s, which BloomGauge can’t account for. It won’t '
                'move models on its own; restores and your own picks still work.' % key
            )
        if key == 'max_model_slots' and (
            key_section not in ('backend', '')
            or not re.fullmatch(r'[0-9]+', value)
            or int(value) < 2
        ):
            settings['slotsError'] = 'The provider must allow at least two resident model slots.'
    if reserve is not None:
        settings['reserveGB'] = reserve
    return settings, None


def configured_reserve_gb(home, options):
    """`memory_reserve_gb` for BloomGauge's load budgets (Darkbloom's default when unreadable)."""
    return provider_settings(home, options)[0]['reserveGB']


def combination_config_error(home, options, environment, require_pair=True, voluntary=True):
    """Why BloomGauge's load arithmetic can't be trusted here, or None; never rewrites it.

    `memory_reserve_gb` is read into the reserve rather than refused. With `voluntary` (the
    default), knobs that change Darkbloom's load admission and that BloomGauge can't model
    also count; they stop automatic moves only, never restores or the user's own picks.
    """
    if voluntary:
        knobs = sorted(k for k in environment if k in ADMISSION_ENV and environment[k] != '')
        if knobs:
            return (
                '%s is set for Darkbloom. BloomGauge can’t predict memory with it, so it '
                'won’t move models on its own; restores and your own picks still work.'
                % ' and '.join(knobs)
            )
    settings, error = provider_settings(home, options)
    return (
        error
        or (settings['memoryError'] if voluntary else None)
        or (settings['slotsError'] if require_pair else None)
    )
