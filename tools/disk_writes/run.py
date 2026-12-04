"""Run the real collector against a fake serving provider and a fake earnings API, under the
write probe, and report where the bytes went."""

import argparse
import io
import json
import os
import pathlib
import random
import shutil
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from unittest.mock import Mock, patch

NATIVE = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'native')
sys.path.insert(0, NATIVE)
sys.path.insert(0, os.path.dirname(__file__))
import wprobe

ap = argparse.ArgumentParser()
ap.add_argument('duration', type=float)
ap.add_argument('--root', default=None)
ap.add_argument('--no-earnings', action='store_true')
ap.add_argument('--rate', type=float, default=1 / 17, help='paid requests per second')
ap.add_argument('--seed', default=None, help='history file made by seed.py')
ap.add_argument('--warmup', type=float, default=20)
args = ap.parse_args()

wprobe.install()
root = pathlib.Path(args.root or tempfile.mkdtemp(prefix='bgprobe-'))
root.mkdir(parents=True, exist_ok=True)
home = root / 'home'
(home / '.darkbloom').mkdir(parents=True, exist_ok=True)
(root / 'tmp').mkdir(exist_ok=True)
os.environ['HOME'] = str(home)
os.environ['TMPDIR'] = str(root / 'tmp')
data = root / 'data' / 'history.sqlite3'
data.parent.mkdir(parents=True, exist_ok=True)
(home / '.darkbloom/auth_token').write_text('tok-probe')
if args.seed:
    shutil.copy(args.seed, data)

MODEL = 'mlx-community/gemma-4-26b-qat-4bit'
ACCOUNT = 'acct-probe-0001'
rng = random.Random(7)
T0 = time.time()

ledger = []  # newest last
next_id = [1000000]


def iso(t):
    return datetime.fromtimestamp(t, timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.%fZ')


def add_credit(t, base=False):
    next_id[0] += 1
    ledger.append(
        {
            'id': next_id[0],
            'created_at': iso(t),
            'model': 'base_reward' if base else MODEL,
            'amount_micro_usd': 5000 if base else rng.randint(50, 900),
            'completion_tokens': 0 if base else rng.randint(20, 900),
            'prompt_tokens': 0 if base else rng.randint(100, 20000),
            'provider_id': 'prov-probe',
        }
    )


# 1000+ earlier credits, one per ~17 s going back
t = T0 - 17 * 3000
while t < T0:
    add_credit(t, base=rng.random() < 0.06)
    t += 17

state = {'tokens': 5_000_000, 'requests': 40_000, 'busy_until': 0}


def earnings_payload():
    latest = ledger[-1000:][::-1]
    return {
        'account_id': ACCOUNT,
        'available_balance_micro_usd': 123_000_000,
        'total_micro_usd': 456_000_000,
        'count': len(ledger),
        'earnings': latest,
    }


class Response(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def fake_open(self, request, *a, **k):
    url = request.full_url if hasattr(request, 'full_url') else str(request)
    if 'account-earnings' in url and not args.no_earnings:
        return Response(json.dumps(earnings_payload()).encode())
    raise urllib.error.URLError('probe: no network for ' + url)


def fake_urlopen(request, *a, **k):
    url = request.full_url if hasattr(request, 'full_url') else str(request)
    raise urllib.error.URLError('probe: no network for ' + url)


urllib.request.urlopen = fake_urlopen
urllib.request.OpenerDirector.open = fake_open

stop = threading.Event()


def provider():
    """daemon-state.json every 3 s, requests arrive at args.rate, busy 12 s each."""
    path = home / '.darkbloom/daemon-state.json'
    pid = os.getpid()
    started = T0 - 3600
    while not stop.is_set():
        now = time.time()
        if rng.random() < args.rate * 3:
            state['requests'] += 1
            state['tokens'] += rng.randint(20, 900)
            state['busy_until'] = now + 12
            add_credit(now + 5)
        if rng.random() < 3 / 300:
            add_credit(now, base=True)
        d = {
            'pid': pid,
            'process_identity': {'pid': pid, 'start_time_micros': int(started * 1e6)},
            'version': '0.10.1',
            'written_at': now,
            'started_at': started,
            'coordinator_url': 'wss://coordinator.invalid',
            'attestation_public_key': 'probe-attestation-key',
            'current_model': MODEL,
            'warm_models': [MODEL],
            'advertised_models': [MODEL],
            'startup_preload_pending_models': [],
            'inference_active': now < state['busy_until'],
            'lifecycle': {},
            'runtime_capabilities': [],
            'stats': {
                'requests_served': state['requests'],
                'tokens_generated': state['tokens'],
                'usage_gaps': 0,
            },
            'capacity': {
                'total_memory_gb': 48,
                'gpu_memory_active_gb': 17.5,
                'gpu_memory_cache_gb': 0,
            },
            'trust': {
                'trust_level': 'hardware',
                'status': 'online',
                'reason': 'MDM verification passed',
                'received_at': started + 60,
                'authorization': {
                    'path': 'legacy',
                    'reason': 'legacy_verification_active',
                    'protocol': 1,
                },
            },
        }
        tmp = path.with_suffix('.tmp')
        tmp.write_text(json.dumps(d))
        tmp.replace(path)
        stop.wait(3)


import bloom_log

bloom_log.setup(data)

alive = lambda identity: True if identity else None
patches = [
    patch('optimizer.matching_process', alive),
    patch('manager.matching_process', alive),
    patch('provider_control.matching_process', alive),
]
for p in patches:
    p.start()

import collector

c = collector.Collector(
    home=home,
    data_path=data,
    usage_network_enabled=False,
    discovery_enabled=False,
    support_network_enabled=False,
)
c.sessions.probe = Mock(return_value=True)
threading.Thread(target=provider, daemon=True).start()


def identity():
    o = c.optimizer
    while not stop.is_set():
        try:
            raw = json.loads((home / '.darkbloom/daemon-state.json').read_text())
            with o.lock:
                o.identity_at = time.time()
                o.identity_ok = True
                o.device_identity_ok = True
                o.identity_hardware = True
                o.identity_session = (raw.get('started_at'), raw.get('pid'))
                o.identity_provider = 'prov-probe'
        except Exception:
            pass
        stop.wait(5)


threading.Thread(target=identity, daemon=True).start()
c.start()
time.sleep(args.warmup)
snap = c.snapshot or {}
print('tracking:', (snap.get('provider') or {}).get('tracking'))
print(
    'online:',
    (snap.get('provider') or {}).get('online'),
    'earnings status:',
    (snap.get('earnings') or {}).get('status'),
)
wprobe.ENABLED = True
io0 = wprobe.process_io()
t0 = time.time()
time.sleep(args.duration)
elapsed = time.time() - t0
io1 = wprobe.process_io()
wprobe.ENABLED = False
stop.set()
c.stop.set()
print(wprobe.report(elapsed, top=30))
print(
    'process wchar delta %.1f MB (%.2f GB/day), write_bytes delta %.1f MB'
    % (
        (io1['wchar'] - io0['wchar']) / 1e6,
        (io1['wchar'] - io0['wchar']) / elapsed * 86400 / 1e9,
        (io1['write_bytes'] - io0['write_bytes']) / 1e6,
    )
)
for p in sorted(data.parent.iterdir()):
    print(p.name, p.stat().st_size)
sys.stdout.flush()
os._exit(0)
