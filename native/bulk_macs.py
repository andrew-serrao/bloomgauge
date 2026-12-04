"""Find and add Macs in bulk (My Macs, phase 3 of the fleet work, Oct 23 2026).

"Find Macs on my Tailscale network" lists the Macs in this Tailscale network that have Phone access
on and answer as BloomGauge; ticking them all adds up to MAX_ADD at once. It is the typed name and
pasted address of "Connect a Mac", done for many Macs, and it adds nothing the single add would
refuse: every Mac is read once before it is saved, and its install is pinned the same way.

Local only and started by a press. Nothing leaves the Tailscale network: the Macs are found from
`tailscale status --json` on this Mac, and each is asked for the same read-only summary My Macs
reads (machines.fetch_summary: https, no redirects, no proxy, no credentials). Macs that belong to
another account are never asked.

The work runs in the background, one job at a time, and the page polls it:
    discover        start the search (or join the one running)
    add-many        start adding `peers` ([{url, name?}], at most MAX_ADD)
    discover-status the running or last job, with its rows
"""

import copy
import http.client
import re
import threading
import time
import urllib.error
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed

import machines
from machines import fetch_summary, label, origin, validate_summary
from remote import PHONE_PORTS, CheckFailed

# Macs added in one press.
MAX_ADD = 100
# Macs a search asks, at most, and how many requests run at once: one per Mac and phone-access
# port, so a quiet network of 500 Macs finishes in about a minute and a busy one far sooner.
MAX_CANDIDATES = 1000
PROBE_WORKERS = 48
PROBE_TIMEOUT = 2
# Reads that check Macs before they are saved.
VERIFY_WORKERS = 16
# The request body cap for these actions (collector.py): 100 Macs, a 48-character name and a
# 220-character address each, in the widest UTF-8, is about 45 KB.
BODY_MAX = 65536
ACTIONS = ('discover', 'add-many', 'discover-status')
# This name is what a Mac calls itself until its owner renames it (machines.local_summary).
DEFAULT_NAME = 'This Mac'

REASONS = {
    'refused': (
        "Phone access is on, but this Mac won't take your Tailscale login. It may belong to "
        'another account, or be tagged without your login on its list.'
    ),
    'old': 'It answers, but not as BloomGauge Phone access. Update BloomGauge on it.',
    'unreadable': 'It answers, but BloomGauge could not read the reply. Update BloomGauge on it.',
    'silent': 'No answer. Phone access may be off or on a custom port, or the Mac is asleep.',
}
# Which failure to show when a Mac fails on every port it was asked: the most useful first.
WORST_FIRST = ('refused', 'old', 'unreadable', 'silent')


class BulkError(ValueError):
    """A problem the person can act on; the message is shown as written."""


def outcome(error):
    """Why a read of another Mac failed, as one of REASONS' keys."""
    if isinstance(error, urllib.error.HTTPError):
        # 403: Phone access refused this login. Anything else is something other than BloomGauge
        # (or a BloomGauge too old to have the summary).
        return 'refused' if error.code == 403 else 'old'
    # No connection, a timeout or a broken one: nothing is listening, or the Mac is asleep.
    if isinstance(error, (OSError, http.client.HTTPException)):
        return 'silent'
    return 'unreadable'


def host_name(address):
    """The Mac's Tailscale name (the first part of its address), as a fallback label."""
    return address.split('//', 1)[-1].split('.', 1)[0][:48]


def default_name(own, fallback):
    """What to call a Mac: the name it gave itself, else its Tailscale name. A fleet of Macs
    nobody renamed would otherwise all be "This Mac"."""
    own = own.strip() if isinstance(own, str) else ''
    if own and own != DEFAULT_NAME:
        return own[:48]
    return (fallback or own or DEFAULT_NAME)[:48]


def candidates(status):
    """(Macs to ask, how many were left out and why) from a `tailscale status --json`.

    Asked: online Macs on this account, and tagged Macs (a tagged Mac has no owner, so it may
    still list this login). Left out: offline, not a Mac, another account's, no usable address."""
    node = status.get('Self') if isinstance(status.get('Self'), dict) else {}
    if status.get('BackendState') != 'Running':
        raise BulkError('Open Tailscale on this Mac and connect, then try again.')
    if node.get('Tags'):
        raise BulkError(
            'This Mac is tagged in Tailscale, so it cannot read other Macs. Use a Mac signed in '
            'as a person for this dashboard.'
        )
    peers = status.get('Peer')
    skipped = {'offline': 0, 'notMac': 0, 'otherAccount': 0, 'noAddress': 0}
    found = []
    for peer in peers.values() if isinstance(peers, dict) else ():
        if not isinstance(peer, dict):
            continue
        system = str(peer.get('OS', '')).strip().lower()
        if system and system != 'macos':
            skipped['notMac'] += 1
        elif not peer.get('Online'):
            skipped['offline'] += 1
        elif not peer.get('Tags') and str(peer.get('UserID')) != str(node.get('UserID')):
            skipped['otherAccount'] += 1
        else:
            dns = str(peer.get('DNSName', '')).rstrip('.').lower()
            try:
                origin(f'https://{dns}:{PHONE_PORTS[0]}')
            except ValueError:
                skipped['noAddress'] += 1
                continue
            host = re.sub(r'[\x00-\x1f]', '', str(peer.get('HostName') or '')).strip()
            found.append({'dns': dns, 'host': host[:48] or host_name(dns)})
    found.sort(key=lambda c: [int(t) if t.isdigit() else t for t in re.split(r'(\d+)', c['host'])])
    skipped['truncated'] = max(0, len(found) - MAX_CANDIDATES)
    return found[:MAX_CANDIDATES], skipped


class BulkMacs:
    def __init__(self, fleet, probe=None, stop=None):
        """`fleet`: the Machines object these Macs are added to. `probe(address)`: one read of a
        Mac's summary, for a search (tests pass their own)."""
        self.fleet = fleet
        self.probe = probe or (lambda address: fetch_summary(address, 24, timeout=PROBE_TIMEOUT))
        self.stop = stop or threading.Event()
        self.lock = threading.Lock()
        self.job = None

    # -- the page's calls -------------------------------------------------------------------

    def run(self, data, remote):
        action = data.get('action')
        if action == 'discover' and set(data) == {'action'}:
            return self.discover(remote)
        if action == 'add-many' and set(data) == {'action', 'peers'}:
            return self.add_many(data['peers'])
        if action == 'discover-status' and set(data) == {'action'}:
            return self.status()
        raise BulkError('Unknown Mac connection action.')

    def status(self):
        with self.lock:
            job = copy.deepcopy(self.job)
        if job and job['state'] == 'running' and job['kind'] == 'discover':
            job['rows'] = []  # the page shows the list when the search is done
        return {'job': job}

    def begin(self, kind, total, **extra):
        job = {
            'id': uuid.uuid4().hex,
            'kind': kind,
            'state': 'running',
            'total': total,
            'done': 0,
            'rows': [],
            'error': None,
            'limit': machines.LIMIT,
            **extra,
        }
        with self.lock:
            if self.job and self.job['state'] == 'running':
                raise BulkError('Another search or add is still running. Wait for it to finish.')
            self.job = job
        return job

    def end(self, job, error=None):
        with self.lock:
            job['state'] = 'failed' if error else 'done'
            job['error'] = error
            job['finished'] = time.time()

    def room(self):
        return max(0, machines.LIMIT - 1 - len(self.fleet.peers))

    # -- find -------------------------------------------------------------------------------

    def discover(self, remote):
        with self.lock:
            running = bool(
                self.job and self.job['state'] == 'running' and self.job['kind'] == 'discover'
            )
        if running:
            return self.status()
        if remote is None or not remote.binary():
            raise BulkError('Install Tailscale on this Mac and sign in, then try again.')
        try:
            status = remote.read(['status', '--json'])
        except CheckFailed as error:
            raise BulkError(str(error)) from None
        except ValueError:
            raise BulkError('Tailscale returned an unreadable status. Try again.') from None
        found, skipped = candidates(status)
        job = self.begin('discover', len(found), skipped=skipped)
        threading.Thread(
            target=self.scan, args=(job, found), name='bloom-find-macs', daemon=True
        ).start()
        return self.status()

    def ask(self, address):
        """(kind, summary) from one Mac at one address; kind is 'ok' or a key of REASONS."""
        if self.stop.is_set():
            return 'silent', None
        try:
            return 'ok', validate_summary(self.probe(address), 24)
        except Exception as error:
            return outcome(error), None

    def scan(self, job, found):
        try:
            with ThreadPoolExecutor(PROBE_WORKERS, thread_name_prefix='bloom-probe') as pool:
                futures = {}
                answers = [{} for _ in found]
                for i, c in enumerate(found):
                    for port in PHONE_PORTS:
                        address = origin(f'https://{c["dns"]}:{port}')
                        futures[pool.submit(self.ask, address)] = (i, port, address)
                for future in as_completed(futures):
                    i, port, address = futures[future]
                    answers[i][port] = (address, *future.result())
                    if len(answers[i]) == len(PHONE_PORTS):
                        row = self.row(found[i], answers[i])
                        with self.lock:
                            job['rows'].append(row)
                            job['done'] += 1
                    if self.stop.is_set():
                        pool.shutdown(wait=False, cancel_futures=True)
                        break
            with self.lock:
                job['rows'].sort(key=lambda r: r['sort'])
                # Two Macs with one install id (a copied disk): the first by name is kept.
                firsts = {}
                for r in job['rows']:
                    if r['status'] == 'ready':
                        first = firsts.setdefault(r['installation'], r['name'])
                        if first is not r['name']:
                            r.update(
                                status='duplicate',
                                reason=f'Same BloomGauge install as {first}. Each Mac needs its own install.',
                            )
                job['rows'].sort(key=lambda r: (r['status'] != 'ready', r['sort']))
                for r in job['rows']:
                    del r['sort']
                job['room'] = self.room()
            self.end(job)
        except Exception:
            self.end(job, 'The search stopped. Try again.')

    def row(self, c, answers):
        """One Mac's line from what each phone-access port said."""
        sort = [int(t) if t.isdigit() else t for t in re.split(r'(\d+)', c['host'].lower())]
        for port in PHONE_PORTS:
            address, kind, report = answers[port]
            if kind != 'ok':
                continue
            row = {
                'sort': sort,
                'host': c['host'],
                'url': address,
                'name': default_name(report['name'], c['host']),
                'chip': report['chip'] or None,
                'memoryGB': report['memoryGB'],
                'installation': report['installation'],
                'status': 'ready',
                'reason': None,
            }
            with self.fleet.lock:
                known = {p['installation'] for p in self.fleet.peers}
                urls = {p['url'] for p in self.fleet.peers}
            if report['installation'] == self.fleet.c.installation:
                row.update(status='this-mac', reason='This is the dashboard Mac.')
            elif address in urls or report['installation'] in known:
                row.update(status='added', reason='Already in My Macs.')
            return row
        kinds = [answers[p][1] for p in PHONE_PORTS]
        kind = next(k for k in WORST_FIRST if k in kinds)
        return {
            'sort': sort,
            'host': c['host'],
            'url': None,
            'name': c['host'],
            'chip': None,
            'memoryGB': None,
            'installation': None,
            'status': kind,
            'reason': REASONS[kind],
        }

    # -- add --------------------------------------------------------------------------------

    def add_many(self, peers):
        if type(peers) is not list or not 1 <= len(peers) <= MAX_ADD:
            raise BulkError(f'Add 1 to {MAX_ADD} Macs at a time.')
        if any(
            type(p) is not dict or 'url' not in p or not set(p) <= {'name', 'url'} for p in peers
        ):
            raise BulkError('Invalid Mac request.')
        if not self.fleet.operations.acquire(blocking=False):
            raise BulkError('A Mac connection is already being checked. Try again shortly.')
        try:
            job = self.begin('add', len(peers))
        except BulkError:
            self.fleet.operations.release()
            raise
        threading.Thread(
            target=self.add, args=(job, peers), name='bloom-add-macs', daemon=True
        ).start()
        return self.status()

    def add(self, job, peers):
        try:
            rows = self.plan(job, peers)
            check = [r for r in rows if r['status'] == 'checking']
            with ThreadPoolExecutor(VERIFY_WORKERS, thread_name_prefix='bloom-verify') as pool:
                futures = {pool.submit(self.verify, r['url']): r for r in check}
                for future in as_completed(futures):
                    futures[future]['report'], futures[future]['kind'] = future.result()
                    with self.lock:
                        job['done'] += 1
            with self.fleet.lock:
                self.save(rows)
            with self.lock:
                job['rows'] = [{k: r[k] for k in ('url', 'name', 'status', 'reason')} for r in rows]
                job['room'] = self.room()
            self.end(job)
        except Exception:
            self.end(job, 'Adding stopped. Check My Macs for the Macs that were added.')
        finally:
            self.fleet.operations.release()

    def plan(self, job, peers):
        """A row for each Mac asked for; the ones that cannot be added say why here."""
        rows, urls, listed = [], set(p['url'] for p in self.fleet.peers), set()
        for p in peers:
            row = {'url': p['url'], 'name': p.get('name'), 'status': 'checking', 'reason': None}
            if not isinstance(p['url'], str) or len(p['url']) > 220:
                row.update(
                    url=str(p['url'])[:60], status='invalid', reason='Not a Phone access address.'
                )
                rows.append(row)
                continue
            try:
                row['url'] = origin(p['url'])
            except ValueError:
                row.update(status='invalid', reason='Not a Phone access address.')
            else:
                try:
                    if row['name'] is not None:
                        row['name'] = label(row['name'])
                except ValueError:
                    row.update(status='invalid', reason='Give this Mac a name of 1–48 characters.')
                else:
                    if row['url'] in urls:
                        row.update(status='already', reason='Already in My Macs.')
                    elif row['url'] in listed:
                        row.update(status='duplicate', reason='Listed twice.')
                    listed.add(row['url'])
            rows.append(row)
        with self.lock:
            job['total'] = sum(1 for r in rows if r['status'] == 'checking')
            job['rows'] = [{k: r[k] for k in ('url', 'name', 'status', 'reason')} for r in rows]
        return rows

    def verify(self, address):
        try:
            return validate_summary(self.fleet.fetcher(address, 24), 24), 'ok'
        except Exception as error:
            return None, outcome(error)

    def save(self, rows):
        """Add the Macs that answered, in the order asked, until My Macs is full. One write."""
        fleet = self.fleet
        added = False
        for r in rows:
            if r['status'] != 'checking':
                continue
            report = r.pop('report', None)
            kind = r.pop('kind', 'silent')
            if report is None:
                r.update(status='failed', reason=REASONS[kind])
            elif report['installation'] == fleet.c.installation or any(
                p['installation'] == report['installation'] for p in fleet.peers
            ):
                r.update(status='already', reason='This Mac is already in My Macs.')
            elif len(fleet.peers) >= machines.LIMIT - 1:
                r.update(
                    status='limit',
                    reason=f'My Macs shows up to {machines.LIMIT} Macs including this one.',
                )
            else:
                r['name'] = r['name'] or default_name(report['name'], host_name(r['url']))
                fleet.peers.append(
                    {'name': r['name'], 'url': r['url'], 'installation': report['installation']}
                )
                r.update(status='added', reason=None)
                added = True
        if added:
            fleet.persist()
