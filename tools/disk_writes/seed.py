"""Build a realistic history.sqlite3 for the probe: every table the app creates (through the
real modules), then the big ones filled the way 45 days of a serving Mac fills them."""

import argparse
import os
import pathlib
import shutil
import sqlite3
import sys
import tempfile
import time
import urllib.error
import urllib.request

NATIVE = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'native')
sys.path.insert(0, NATIVE)

ap = argparse.ArgumentParser()
ap.add_argument('out')
ap.add_argument('--days', type=int, default=45)
ap.add_argument('--credits-per-day', type=int, default=5500)
args = ap.parse_args()

out = pathlib.Path(args.out)
root = pathlib.Path(tempfile.mkdtemp(prefix='bgseed-'))
home = root / 'home'
home.mkdir()
os.environ['HOME'] = str(home)
data = root / 'data' / 'history.sqlite3'
data.parent.mkdir()


def no_network(*a, **k):
    raise urllib.error.URLError('seed: no network')


urllib.request.urlopen = no_network
urllib.request.OpenerDirector.open = lambda self, *a, **k: no_network()

import collector

c = collector.Collector(
    home=home,
    data_path=data,
    usage_network_enabled=False,
    discovery_enabled=False,
    support_network_enabled=False,
)
db = c.history.db
c.history.db.commit()
dev = c.demand_identity()[1] or 'dev-probe'
print('device', dev)

ACCOUNT = 'acct-probe-0001'
MODEL = 'mlx-community/gemma-4-26b-qat-4bit'
T = int(time.time())
D = args.days
N = D * 86400
t0 = time.time()


def step(name, sql, params=()):
    s = time.time()
    db.execute(sql, params)
    db.commit()
    n = db.execute('SELECT changes()').fetchone()[0]
    print('%-26s %9d rows %6.1fs' % (name, n, time.time() - s), flush=True)


CTE = 'WITH RECURSIVE n(i) AS (SELECT 0 UNION ALL SELECT i+1 FROM n WHERE i<%d) '

step(
    'samples',
    CTE % N
    + 'INSERT OR REPLACE INTO samples SELECT :t-:n+i, abs(random()%4000)/100.0, abs(random()%5000)/100.0, abs(random()%9000)/100.0, 20.0+abs(random()%100)/50.0, 50.0+abs(random()%200)/20.0, 55.0+abs(random()%200)/20.0 FROM n WHERE i%20!=7',
    {'t': T, 'n': N},
)
step(
    'pulse_rates',
    CTE % N
    + 'INSERT OR REPLACE INTO pulse_rates SELECT :a, i/86400+1, :t-:n+i, abs(random()%1000)/100.0, abs(random()%1000)/100.0 FROM n WHERE i%25!=3',
    {'a': ACCOUNT, 't': T, 'n': N},
)
step(
    'traffic_intervals',
    CTE % N
    + 'INSERT OR REPLACE INTO traffic_intervals SELECT :a, i/86400+1, :t-:n+i, :t-:n+i+1, abs(random()%900), abs(random()%3), abs(random()%900)/1.0, abs(random()%900)/1.0, abs(random()%3)/1.0, abs(random()%3)/1.0 FROM n',
    {'a': ACCOUNT, 't': T, 'n': N},
)
K = D * args.credits_per_day
span = N / K
step(
    'credits',
    CTE % K
    + "INSERT INTO credits SELECT :a, i+1, :t-:n+i*:span, CASE WHEN i%18=0 THEN 'base_reward' ELSE :m END, 50+abs(random()%9000), abs(random()%900) FROM n",
    {'a': ACCOUNT, 't': T, 'n': N, 'span': span, 'm': MODEL},
)
step(
    'opt_credits',
    CTE % K
    + "INSERT INTO opt_credits SELECT :a, i+1, 'prov-probe', :t-:n+i*:span, CASE WHEN i%18=0 THEN 'base_reward' ELSE :m END, 50+abs(random()%9000), abs(random()%900) FROM n",
    {'a': ACCOUNT, 't': T, 'n': N, 'span': span, 'm': MODEL},
)
step(
    'workload_tokens',
    CTE % K
    + 'INSERT INTO workload_tokens SELECT :a, i+1, abs(random()%20000), abs(random()%900) FROM n',
    {'a': ACCOUNT},
)
M = D * 1440
for table in ('opt_ready_minutes', 'opt_minutes'):
    step(
        table,
        (CTE % M)
        + 'INSERT OR REPLACE INTO '
        + table
        + ' SELECT :a, :d, (:t-:n)/60*60+i*60, :m, 60.0, abs(random()%4)/1.0, abs(random()%1500)/1.0, abs(random()%60)/1.0 FROM n',
        {'a': ACCOUNT, 'd': dev, 't': T, 'n': D * 86400, 'm': MODEL},
    )
db.execute('DELETE FROM opt_coverage')
db.execute('INSERT INTO opt_coverage VALUES(?,?,?)', (ACCOUNT, T - N, T))
models = 13
step(
    'opt_network',
    CTE % (M * models)
    + "INSERT OR REPLACE INTO opt_network SELECT (:t-:n)/60*60+(i/%d)*60, 'model-'||(i%%%d), abs(random()%%30), abs(random()%%5), abs(random()%%80), abs(random()%%70) FROM n"
    % (models, models),
    {'t': T, 'n': N},
)
step(
    'concurrency_observations',
    CTE % (D * 2880)
    + 'INSERT OR IGNORE INTO concurrency_observations SELECT :a, :d, :t-:n+i*30, i/2880+1, \'["m"]\', \'{"at":1,"receivedAt":2,"active":3,"limit":4,"score":0.9,"failedJobs":0,"totalJobs":5,"responseTimeMs":600}\' FROM n',
    {'a': ACCOUNT, 'd': dev, 't': T, 'n': N},
)
step(
    'opportunity_observations',
    CTE % (D * 2880)
    + "INSERT OR IGNORE INTO opportunity_observations SELECT :a, :d, :t-:n+i*30, :t-:n+i*30, 'v', hex(randomblob(5000)) FROM n",
    {'a': ACCOUNT, 'd': dev, 't': T, 'n': N},
)
db.execute("INSERT OR REPLACE INTO cache VALUES('account', ?, ?)", (T, '"%s"' % ACCOUNT))
db.commit()
c.stop.set()
c.history.close()
for suffix in ('', '-wal', '-shm'):
    p = pathlib.Path(str(data) + suffix)
    if p.exists():
        print(p.name, p.stat().st_size // 10**6, 'MB')
x = sqlite3.connect(str(data))
x.execute('PRAGMA wal_checkpoint(TRUNCATE)')
x.close()
shutil.copy(data, out)
print('seed file', out, out.stat().st_size // 10**6, 'MB; total %.0fs' % (time.time() - t0))
