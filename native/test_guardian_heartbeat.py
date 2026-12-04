"""Guardian G7 offline notices (code name: outside alarm, guardian_heartbeat.py) against a local
mock of the website.

FakeWorker implements the contract (G7-OUTSIDE-ALARM-DESIGN.md §6) in memory: register, beat,
test and delete, sealed-notice checks (§5.4, including the ES256 signature), the sweep that sends
notices, incidents and acks, and a fake push service. Nothing here talks to bloomformac.com or
reads the user's push keys or Keychain: every alarm gets an injected transport (or a loopback
base), every WebPush lives in a temporary folder with keys made for the test, and every system
reading (ioreg, pmset, sysctl) is a stand-in.
"""

import base64
import copy
import hashlib
import http.server
import json
import logging
import os
import pathlib
import re
import secrets
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from types import SimpleNamespace
from unittest import mock

import guardian_heartbeat as gh
from guardian_heartbeat import OutsideAlarm, plan, sleep_kind, quiet_setting
from web_push import WebPush, libraries

BASE = gh.ENDPOINT  # the in-process transport below never leaves this process
CONTACT = 'mailto:operator@bloom-demo.com'
ACCOUNT = 'account-hash-for-tests'
T0 = 1_790_000_000.0
STATES = set(gh.STATES)
VERSION = re.compile(r'\d{1,3}\.\d{1,3}\.\d{1,4}(?:-beta\d{1,3})?')
NATIVE = pathlib.Path(__file__).resolve().parent


def b64(value):
    return base64.urlsafe_b64encode(value).decode().rstrip('=')


def unb64(text):
    return base64.urlsafe_b64decode(text + '=' * (-len(text) % 4))


def subscription(target):
    _, _, ec, serialization, _ = libraries()
    private = ec.generate_private_key(ec.SECP256R1())
    public = private.public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
    )
    auth = secrets.token_bytes(16)
    return {'endpoint': target, 'keys': {'p256dh': b64(public), 'auth': b64(auth)}}, (private, auth)


def decrypt(body, keys):
    import http_ece

    private, auth = keys
    return json.loads(
        http_ece.decrypt(body, private_key=private, auth_secret=auth, version='aes128gcm')
    )


def sha(text):
    return hashlib.sha256(text.encode()).hexdigest()


def token_exp(e):
    token = e['headers']['authorization'].split('t=', 1)[1].split(',', 1)[0]
    return json.loads(unb64(token.split('.')[1]))['exp']


class FakeWorker:
    """The website's side of the contract, in memory, on the test's clock."""

    def __init__(self, clock):
        self.clock = clock
        self.rows, self.receipts = {}, set()
        self.log = []  # (method, route, body, headers)
        self.replies = []  # scripted answers, used first: (status or None, payload, headers)
        self.pushes = []  # (endpoint, headers, body bytes, incident id or 'test')
        self.push_codes = {}
        self.full = False
        self.last_test = {}
        self.tests_today = {}
        self.mode = 'on'  # 'off': the kill switch (register, beat and test answer 503)

    # -- transport (what OutsideAlarm calls) --

    def transport(self, method, url, body, headers, timeout, base=BASE):
        route = {
            base + '/register': 'register',
            base + '/beat': 'beat',
            base + '/test': 'test',
            base: 'delete',
        }.get(url)
        assert route is not None, url
        assert (method == 'DELETE') == (route == 'delete'), (method, route)
        assert headers.get('Content-Type') == 'application/json'
        assert 0 < timeout <= 12
        data = json.loads(body)
        self.log.append((method, route, data, dict(headers)))
        if len(body) > (1024 if route in ('register', 'delete') else 16384):
            return 413, json.dumps({'message': 'Request too large'}).encode(), {}
        if self.mode == 'off' and route != 'delete':
            paused = json.dumps({'message': 'Outside alarm paused'}).encode()
            return 503, paused, {'Retry-After': '3600'}
        if self.replies:
            status, payload, extra = self.replies.pop(0)
            if status is None:
                raise OSError('network down')
            return status, json.dumps(payload).encode() if payload is not None else b'', extra
        status, payload, extra = getattr(self, route)(data, headers)
        return status, json.dumps(payload).encode() if payload is not None else b'', extra

    def secret(self, headers):
        found = re.fullmatch(r'Bearer ([0-9a-f]{64})', headers.get('Authorization', ''))
        return found.group(1) if found else None

    def bad(self):
        return 400, {'message': 'Invalid request'}, {}

    # -- routes --

    def register(self, data, headers):
        secret = self.secret(headers)
        if secret is None:
            return 401, {'message': 'Unauthorized'}, {}
        if (
            set(data) != {'schema', 'id', 'appVersion'}
            or data['schema'] != 1
            or not re.fullmatch(r'[0-9a-f]{32}', str(data['id']))
            or not VERSION.fullmatch(str(data['appVersion']))
        ):
            return self.bad()
        if sha(data['id'] + sha(secret)) in self.receipts:
            return 403, {'message': 'Request could not be accepted'}, {}
        row = self.rows.get(data['id'])
        if row:
            code = 200 if row['secret'] == sha(secret) else 403
            return code, {'status': 'registered'} if code == 200 else {'message': 'no'}, {}
        if self.full:
            full = {'message': 'Outside alarm is full. Try again later.'}
            return 429, full, {'Retry-After': '3600'}
        self.rows[data['id']] = {
            'secret': sha(secret),
            'version': data['appVersion'],
            'seq': 0,
            'last_seen': None,
            'state': None,
            'due': None,
            'grace': 900,
            'quiet': None,
            'envelopes': [],
            'ctx': None,
            'incident': None,
            'last_alert': None,
        }
        return 201, {'status': 'registered'}, {}

    def auth(self, data, headers):
        secret = self.secret(headers)
        if secret is None:
            return None, (401, {'message': 'Unauthorized'}, {})
        row = self.rows.get(data.get('id'))
        if row is None:
            return None, (404, {'message': 'Unknown alarm'}, {})
        if row['secret'] != sha(secret):
            return None, (403, {'message': 'Request could not be accepted'}, {})
        return row, None

    def check_envelope(self, e, now, topic=True):
        """None when the sealed alert passes §5.4, else the reason."""
        from py_vapid import jwt as vapid_jwt

        if not isinstance(e, dict) or set(e) != {'ref', 'endpoint', 'headers', 'body'}:
            return 'format'
        if not re.fullmatch(r'[a-z0-9]{1,8}', str(e['ref'])):
            return 'format'
        u = urllib.parse.urlsplit(e['endpoint'])
        if (
            u.scheme != 'https'
            or u.port
            or u.query
            or u.fragment
            or u.username
            or not u.path.strip('/')
            or not (
                re.fullmatch(r'[a-z0-9-]+\.push\.apple\.com', u.hostname or '')
                or u.hostname in ('fcm.googleapis.com', 'updates.push.services.mozilla.com')
            )
        ):
            return 'host'
        h = e['headers']
        required = {'authorization', 'content-encoding', 'ttl', 'urgency'}
        if not isinstance(h, dict) or not required <= set(h) or set(h) - required - {'topic'}:
            return 'format'
        if 'topic' in h and (not topic or not re.fullmatch(r'[A-Za-z0-9_-]{1,32}', h['topic'])):
            return 'format'
        if h['content-encoding'] != 'aes128gcm' or h['urgency'] not in (
            'very-low',
            'low',
            'normal',
            'high',
        ):
            return 'format'
        if not h['ttl'].isdigit() or not 60 <= int(h['ttl']) <= 86400:
            return 'format'
        found = re.fullmatch(r'vapid t=([^,]+), ?k=([A-Za-z0-9_-]{87})', h['authorization'])
        if not found:
            return 'token'
        token, key = found.groups()
        header = json.loads(unb64(token.split('.')[0]))
        if header != {'typ': 'JWT', 'alg': 'ES256'}:
            return 'token'
        try:
            claims = vapid_jwt.decode(token, key)  # verifies the ES256 signature against k
        except Exception:
            return 'token'
        if claims.get('aud') != 'https://' + u.hostname or claims.get('sub') != gh.CONTACT:
            return 'token'
        if claims.get('exp', 0) < now + 3600:
            return 'expiry'
        if claims['exp'] > now + 86400:
            return 'clock'
        body = e['body']
        if not re.fullmatch(r'[A-Za-z0-9_-]+', body) or not 103 <= len(unb64(body)) <= 4096:
            return 'size'
        return None

    def beat(self, data, headers):
        now = self.clock()
        row, failure = self.auth(data, headers)
        if failure:
            return failure
        required = {'schema', 'id', 'seq', 'appVersion', 'state', 'expectWithinSec', 'settings'}
        if not required <= set(data) or set(data) - required - {
            'envelopes',
            'contextEnvelopes',
            'ack',
        }:
            return self.bad()
        seq = data['seq']
        if type(seq) is not int or not 1 <= seq < 2**53:
            return self.bad()
        if seq <= row['seq']:
            return 200, {'status': 'stale', 'lastSeq': row['seq'], 'serverTime': now}, {}
        state, expect, settings = data['state'], data['expectWithinSec'], data['settings']
        if state not in STATES:
            return self.bad()
        if expect is None:
            if state not in gh.QUIET_STATES:
                return self.bad()
        elif type(expect) is not int or not 0 <= expect <= 86400:
            return self.bad()
        if (
            not isinstance(settings, dict)
            or set(settings) != {'graceSec', 'quiet'}
            or settings['graceSec'] not in (600, 900, 1800, 3600)
        ):
            return self.bad()
        quiet = settings['quiet']
        if quiet is not None:
            if (
                set(quiet) != {'start', 'end', 'tzOffsetMin'}
                or not 0 <= quiet['start'] <= 1439
                or not 0 <= quiet['end'] <= 1439
                or quiet['start'] == quiet['end']
                or (quiet['end'] - quiet['start']) % 1440 > 720
                or not -720 <= quiet['tzOffsetMin'] <= 840
            ):
                return self.bad()
        if 'ack' in data and not re.fullmatch(r'[0-9a-f]{16}', str(data['ack'])):
            return self.bad()
        if 'contextEnvelopes' in data and (
            state not in gh.CONTEXT_STATES or not 1 <= len(data['contextEnvelopes']) <= 4
        ):
            return self.bad()
        if 'envelopes' in data and not 0 <= len(data['envelopes']) <= 4:
            return self.bad()
        problems, standing, ctx = [], None, None
        for key in ('envelopes', 'contextEnvelopes'):
            refs = [e.get('ref') for e in data.get(key, []) if isinstance(e, dict)]
            if len(refs) != len(set(refs)):
                return self.bad()  # duplicate refs reject the whole request
        for key in ('envelopes', 'contextEnvelopes'):
            if key not in data:
                continue
            kept, k = [], None
            for e in data[key]:
                reason = self.check_envelope(e, now)
                if reason is None:
                    key_k = e['headers']['authorization'].rsplit('k=', 1)[1]
                    k = k or key_k
                    reason = 'token' if key_k != k else None  # one VAPID key per set
                if reason:
                    problems.append({'ref': e.get('ref'), 'status': 'rejected', 'reason': reason})
                else:
                    kept.append(e)
            if key == 'envelopes':
                standing = kept
            else:
                ctx = kept or None
        row.update(
            seq=seq,
            last_seen=now,
            state=state,
            version=data['appVersion'],
            grace=settings['graceSec'],
            quiet=quiet,
            due=None if expect is None else now + expect + settings['graceSec'],
            ctx=ctx,
        )
        if standing is not None:
            row['envelopes'] = standing
            row['exp'] = min((token_exp(e) for e in standing), default=None)
        incident = row['incident']
        if incident and incident['state'] != 'resolved':
            incident.update(state='resolved', resolvedAt=now)
        if incident and data.get('ack') == incident['id']:
            row['incident'] = incident = None
        return (
            200,
            {
                'status': 'ok',
                'serverTime': now,
                'dueAt': row['due'],
                'envelopes': {
                    'count': len(row['envelopes']),
                    'expiresAt': row.get('exp'),
                    'refresh': not row['envelopes']
                    or (row.get('exp') or 0) - now < 14 * 3600
                    or bool(problems),
                    'problems': problems,
                },
                'incident': copy.deepcopy(incident),
            },
            {},
        )

    def test(self, data, headers):
        now = self.clock()
        row, failure = self.auth(data, headers)
        if failure:
            return failure
        if set(data) != {'schema', 'id', 'envelopes'} or not 1 <= len(data['envelopes']) <= 4:
            return self.bad()
        day = int(now // 86400)
        if self.tests_today.get((data['id'], day), 0) >= 10:
            midnight = str(int((day + 1) * 86400 - now))  # the daily cap lasts until UTC midnight
            return 429, {'message': 'Too many requests.'}, {'Retry-After': midnight}
        if now - self.last_test.get(data['id'], -1e9) < 60:
            busy = {'message': 'Too many requests. Try again in a minute.'}
            return 429, busy, {'Retry-After': '60'}
        self.last_test[data['id']] = now
        self.tests_today[(data['id'], day)] = self.tests_today.get((data['id'], day), 0) + 1
        deliveries, problems = [], []
        for e in data['envelopes']:
            reason = self.check_envelope(e, now, topic=False)
            if reason:
                problems.append({'ref': e.get('ref'), 'status': 'rejected', 'reason': reason})
                continue
            code = self.push_codes.get(e['endpoint'], 201)
            self.pushes.append((e['endpoint'], e['headers'], unb64(e['body']), 'test'))
            deliveries.append({'ref': e['ref'], 'code': code, 'reason': None})
            if code in (404, 410):
                problems.append({'ref': e['ref'], 'status': 'gone', 'code': code})
            elif code in (400, 401, 403, 413):
                refusal = {'ref': e['ref'], 'status': 'rejected', 'reason': 'BadJwtToken'}
                problems.append({**refusal, 'code': code})
        return 200, {'deliveries': deliveries, 'problems': problems}, {}

    def delete(self, data, headers):
        secret = self.secret(headers)
        if secret is None or set(data) != {'schema', 'id'}:
            return self.bad()
        row = self.rows.get(data['id'])
        if row and row['secret'] != sha(secret):
            return 403, {'message': 'Request could not be accepted'}, {}
        self.rows.pop(data['id'], None)
        self.receipts.add(sha(data['id'] + sha(secret)))
        return 204, None, {}

    # -- the sweep (cron Worker) --

    def sweep(self):
        now = self.clock()
        for row in self.rows.values():
            incident = row['incident']
            if row['due'] is None or row['due'] > now:
                continue
            if incident and incident['state'] != 'resolved':
                continue  # one alert per incident
            incident = row['incident'] = {
                'id': secrets.token_hex(8),
                'state': 'sending',
                'silentSince': row['last_seen'],
                'heldUntil': None,
                'alertedAt': None,
                'resolvedAt': None,
                'deliveries': [],
            }
            chosen = row['ctx'] or row['envelopes']
            if not chosen:
                incident['state'] = 'undeliverable'
                continue
            if row['last_alert'] is not None and now - row['last_alert'] < 3600:
                incident.update(state='held', heldUntil=row['last_alert'] + 3600)
                continue
            for e in chosen:
                code = self.push_codes.get(e['endpoint'], 201)
                self.pushes.append((e['endpoint'], e['headers'], unb64(e['body']), incident['id']))
                incident['deliveries'].append(
                    {'ref': e['ref'], 'code': code, 'reason': None, 'tries': 1, 'at': now}
                )
            incident.update(state='alerted', alertedAt=now)
            row['last_alert'] = now

    # -- the same routes over real HTTP on 127.0.0.1 --

    def serve(self):
        worker = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def answer(self, method):
                base = 'http://127.0.0.1:%d/api/alarm/v1' % self.server.server_port
                size = int(self.headers.get('Content-Length', '0'))
                body = self.rfile.read(size)
                headers = {
                    k: self.headers.get(k) for k in ('Content-Type', 'Authorization', 'User-Agent')
                }
                assert headers['User-Agent'] == gh.USER_AGENT
                status, payload, extra = worker.transport(
                    method, base + self.path.replace('/api/alarm/v1', '', 1), body, headers, 8,
                    base=base,
                )
                self.send_response(status)
                for key, value in extra.items():
                    self.send_header(key, value)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def do_POST(self):
                self.answer('POST')

            def do_DELETE(self):
                self.answer('DELETE')

        server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        return server


class FakeAlerts:
    def __init__(self):
        self.sent, self.result = [], 'sent'

    def send(self, account, kind, event_id, title, body, screen='test', now=None, **kwargs):
        self.sent.append(
            {
                'account': account,
                'kind': kind,
                'id': event_id,
                'title': title,
                'body': body,
                'urgent': kwargs.get('urgent'),
            }
        )
        return self.result


class AlarmCase(unittest.TestCase):
    phones = 1

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='bloom-alarm-tests-')
        self.folder = pathlib.Path(self.tmp.name)
        self.t = T0
        self.worker = FakeWorker(lambda: self.t)
        self.push = WebPush(self.folder, clock=lambda: self.t)
        self.keys = {}
        self.push.configure_contact(CONTACT)
        for i in range(self.phones):
            self.add_phone()
        self.alerts = FakeAlerts()
        self.ctx = {
            'account': ACCOUNT,
            'name': 'Studio Mac',
            'verdict': 'earning',
            'quietHours': {'enabled': False, 'start': '22:00', 'end': '07:00'},
        }
        self.root = {'sleepReason': 'Idle Sleep', 'lidClosed': False}
        self.battery = {'onBattery': False, 'percent': 80}
        self.boot = None
        # kern.sleeptime: the Mac last slept a day before the tests start, so a gap in the loop
        # is a stall unless a test puts the Mac to sleep (sleep()).
        self.sleeptime = T0 - 86400
        self.alarm = self.make()

    def tearDown(self):
        self.push.stop.set()
        self.tmp.cleanup()

    def make(self, **kwargs):
        options = dict(
            push=self.push,
            alerts=self.alerts,
            context=lambda now: copy.deepcopy(self.ctx),
            version='1.36.64',
            transport=self.worker.transport,
            clock=lambda: self.t,
            jitter=lambda spread: 0,
            system={
                'root': lambda: dict(self.root),
                'battery': lambda: dict(self.battery),
                'boot': lambda: self.boot,
                'sleep': lambda: self.sleeptime,
            },
        )
        options.update(kwargs)
        return OutsideAlarm(self.folder, **options)

    def sleep(self, seconds, reason='Maintenance Sleep'):
        """The Mac sleeps now (kern.sleeptime) for `seconds`: no tick runs meanwhile; the
        website's sweeper runs every 5 minutes."""
        self.sleeptime = self.t
        self.root = {**self.root, 'sleepReason': reason}
        end = self.t + seconds
        while self.t < end:
            self.t = min(end, self.t + 300)
            self.worker.sweep()

    def dark_wake(self, seconds=45):
        """A maintenance DarkWake: the process runs (the loop ticks every 5 s) with no did-wake
        from the shell, then the Mac goes back to sleep."""
        self.run_for(seconds)

    def add_phone(self, host='web.push.apple.com'):
        sub, keys = subscription('https://%s/Q%s' % (host, secrets.token_hex(8)))
        result = self.push.subscribe(ACCOUNT, sub)
        self.keys[sub['endpoint']] = keys
        self.t += 1  # newest first depends on createdAt
        return result['subscriptionId'], sub

    def calls(self, route):
        return [entry for entry in self.worker.log if entry[1] == route]

    def beats(self):
        return [entry[2] for entry in self.calls('beat')]

    def turn_on(self, **settings):
        self.alarm.enable(True, settings or None)
        self.alarm.tick()
        self.assertTrue(self.alarm.saved['registered'])

    def run_for(self, seconds, step=5):
        """Tick like the loop does (every 5 s on the wall clock)."""
        end = self.t + seconds
        while self.t < end:
            self.t = min(end, self.t + step)
            self.alarm.tick()

    def opened(self, push):
        endpoint, headers, body, _ = push
        return decrypt(body, self.keys[endpoint])


class ConsentTests(AlarmCase):
    def test_nothing_is_created_or_sent_before_opt_in(self):
        for _ in range(3):
            self.alarm.tick()
            self.t += 400
        self.alarm.lifecycle('will-sleep')
        self.alarm.lifecycle('did-wake')
        self.alarm.lifecycle('will-quit', 'user')
        self.alarm.final()
        view = self.alarm.status()
        self.assertEqual(self.worker.log, [])
        self.assertFalse((self.folder / gh.STATE_FILENAME).exists())
        self.assertEqual(view['phase'], 'off')
        self.assertTrue(view['phoneReady'])
        self.assertIsNone(view['alarmId'])

    def test_enable_needs_consent_and_a_phone_that_gets_notifications(self):
        with self.assertRaisesRegex(ValueError, 'Tick the box'):
            self.alarm.enable(False)
        with self.assertRaisesRegex(ValueError, 'Tick the box'):
            self.alarm.enable('yes')
        empty = tempfile.TemporaryDirectory()
        self.addCleanup(empty.cleanup)
        alarm = self.make(push=WebPush(pathlib.Path(empty.name)))
        with self.assertRaises(ValueError) as refused:
            alarm.enable(True)
        self.assertEqual(
            str(refused.exception),
            'First turn on phone notifications (This phone or browser, above). Offline notices '
            'use them.',
        )
        self.assertFalse((pathlib.Path(empty.name) / 'web-push.json').exists())  # no keys made
        self.ctx['offlinePhone'] = False  # Phone is off for Offline notices
        with self.assertRaises(ValueError) as refused:
            self.alarm.enable(True)
        self.assertEqual(
            str(refused.exception), 'First turn on Phone for Offline notices in the list above.'
        )
        self.assertEqual(self.worker.log, [])
        self.assertFalse((self.folder / gh.STATE_FILENAME).exists())
        del self.ctx['offlinePhone']
        view = self.alarm.enable(True, {'graceSec': 1800})
        self.assertEqual(view['phase'], 'starting')
        path = self.folder / gh.STATE_FILENAME
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        saved = json.loads(path.read_text())
        self.assertRegex(saved['id'], r'^[0-9a-f]{32}$')
        self.assertRegex(saved['secret'], r'^[0-9a-f]{64}$')
        self.assertEqual(saved['settings']['graceSec'], 1800)
        with self.assertRaisesRegex(ValueError, 'Choose 10, 15, 30 or 60'):
            self.alarm.update_settings({'graceSec': 5})
        for unknown in ({'graceSec': 900, 'extra': 1}, {'quietHold': True}):
            with self.assertRaises(ValueError) as refused:
                self.alarm.update_settings(unknown)
            self.assertEqual(str(refused.exception), 'Unknown request.')
        for bad in (900.0, True, '900'):
            with self.assertRaises(ValueError):
                self.alarm.update_settings({'graceSec': bad})
        with self.assertRaises(ValueError):
            self.alarm.update_settings({'lidAlert': 1})
        with self.assertRaises(ValueError):
            self.alarm.update_settings({'duringQuiet': 'yes'})
        view = self.alarm.update_settings({'duringQuiet': True, 'lidAlert': False})
        self.assertEqual(
            view['settings'],
            {'graceSec': 1800, 'duringQuiet': True, 'lidAlert': False, 'snoozeUntil': None},
        )

    def test_register_then_the_first_check_in_carries_standing_alerts(self):
        self.turn_on()
        (register,) = self.calls('register')
        self.assertEqual(
            register[2], {'schema': 1, 'id': self.alarm.saved['id'], 'appVersion': '1.36.64'}
        )
        self.assertEqual(register[3]['Authorization'], 'Bearer ' + self.alarm.saved['secret'])
        (beat,) = self.beats()
        self.assertEqual(beat['state'], 'earning')
        self.assertEqual(beat['expectWithinSec'], 330)
        self.assertEqual(beat['settings'], {'graceSec': 900, 'quiet': None})
        self.assertEqual(len(beat['envelopes']), 1)
        self.assertNotIn('contextEnvelopes', beat)
        view = self.alarm.status()
        self.assertEqual(view['phase'], 'on')
        self.assertTrue(view['armed'])
        self.assertEqual(view['alertAt'], self.t + 330 + 900)
        self.assertEqual(view['lastCheckInAt'], self.t)
        self.assertEqual(view['sealed']['phones'], 1)
        self.assertEqual(view['alarmId'], self.alarm.saved['id'][:8])

    def test_status_keys_match_the_card(self):
        # lib/guardian-outside-alarm.ts readAlarm() reads exactly these (OFFLINE-NOTICE-SPEC:
        # settings.duringQuiet replaces quietHold; phoneSwitch is new).
        self.turn_on()
        self.alarm.test()
        view = json.loads(json.dumps(self.alarm.status(), allow_nan=False))
        self.assertEqual(
            set(view),
            {
                'available', 'remote', 'enabled', 'phase', 'phoneReady', 'phones', 'phoneSwitch',
                'state', 'expectWithinSec', 'armed', 'lastCheckInAt', 'alertAt', 'nextCheckInAt',
                'settings', 'graces', 'quietHours', 'sealed', 'problem', 'deletion', 'test',
                'incidents', 'alarmId', 'privacyUrl', 'host', 'development', 'resumeBy',
            },
        )  # fmt: skip
        self.assertEqual(
            set(view['settings']), {'graceSec', 'duringQuiet', 'lidAlert', 'snoozeUntil'}
        )
        self.assertIs(view['settings']['duringQuiet'], False)  # waits for quiet hours
        self.assertIs(view['phoneSwitch'], True)  # no such kind in this context: on
        self.assertEqual(set(view['quietHours']), {'enabled', 'start', 'end', 'usable'})
        self.assertEqual(set(view['sealed']), {'phones', 'expiresAt'})
        self.assertEqual(set(view['deletion']), {'pending', 'nextAttemptAt', 'paused', 'deletedAt'})
        self.assertEqual(
            set(view['test']),
            {
                'pending', 'requestedAt', 'at', 'phones', 'delivered', 'refused', 'reason',
                'retryAt', 'error',
            },
        )  # fmt: skip
        self.assertTrue(view['privacyUrl'].startswith('https://'))
        self.assertNotIn(self.alarm.saved['secret'], json.dumps(view))

    def test_a_restart_resumes_without_asking_again(self):
        self.turn_on()
        again = self.make()
        self.assertTrue(again.saved['enabled'] and again.saved['registered'])
        self.t += 20
        again.tick()
        beats = self.beats()
        self.assertEqual(len(beats), 2)
        self.assertGreater(beats[1]['seq'], beats[0]['seq'])
        self.assertIn('envelopes', beats[1])  # sealed alerts live in memory: sealed again

    def test_the_wave_2_quiet_hold_setting_is_dropped(self):
        """quietHold (the opposite default, notices through quiet hours) isn't carried over:
        everyone starts with notices that wait for quiet hours (duringQuiet False)."""
        self.turn_on()
        path = self.folder / gh.STATE_FILENAME
        saved = json.loads(path.read_text())
        saved['settings'] = {'graceSec': 1800, 'quietHold': False, 'lidAlert': False}
        path.write_text(json.dumps(saved))
        settings = self.make().saved['settings']
        self.assertEqual(
            settings,
            {'graceSec': 1800, 'duringQuiet': False, 'lidAlert': False, 'snoozeUntil': None},
        )

    def test_state_file_rejects_tampering_and_symlinks(self):
        self.turn_on()
        quiet = gh.log.disabled
        gh.log.disabled = True  # the expected "unreadable" warning
        self.addCleanup(setattr, gh.log, 'disabled', quiet)
        path = self.folder / gh.STATE_FILENAME
        path.write_text(json.dumps({'schema': 1, 'enabled': True, 'id': 'x', 'secret': 'y'}))
        self.assertFalse(self.make().saved['enabled'])
        path.unlink()
        other = self.folder / 'elsewhere.json'
        other.write_text('{}')
        os.symlink(other, path)
        self.assertFalse(self.make().saved['enabled'])


class PrivacyTests(AlarmCase):
    phones = 2

    def test_check_ins_are_an_allow_list(self):
        self.ctx.update(
            earnings={'balance': 12.5},
            device='device-id-123',
            raw={'advertised_models': ['gemma-3-27b']},
            quietHours={'enabled': True, 'start': '22:00', 'end': '07:00'},
        )
        self.turn_on()  # notices wait for quiet hours: settings.quiet is sent
        self.assertEqual(self.beats()[0]['settings']['quiet']['end'], 420)
        self.alarm.lifecycle('will-sleep')
        self.alarm.lifecycle('did-wake')
        self.run_for(60)
        allowed = {
            'schema',
            'id',
            'seq',
            'appVersion',
            'state',
            'expectWithinSec',
            'settings',
            'envelopes',
            'contextEnvelopes',
            'ack',
        }
        self.assertGreaterEqual(len(self.beats()), 3)
        for body in self.beats():
            self.assertLessEqual(set(body), allowed)
            self.assertEqual(set(body['settings']), {'graceSec', 'quiet'})
            visible = copy.deepcopy(body)
            for key in ('envelopes', 'contextEnvelopes'):
                for e in visible.get(key, []):
                    e['body'] = '<ciphertext>'
            text = json.dumps(visible)
            for secret in ('$', 'gemma', 'device-id', ACCOUNT, 'Studio', '12.5', 'balance'):
                self.assertNotIn(secret, text)
            self.assertNotIn(self.alarm.saved['secret'], text)
            for e in body.get('envelopes', []) + body.get('contextEnvelopes', []):
                self.assertNotIn(b'Studio', unb64(e['body']))  # the name only inside ciphertext
        for method, route, data, headers in self.worker.log:
            self.assertEqual(set(headers), {'Content-Type', 'Authorization'})


class SchedulerTests(AlarmCase):
    def test_regular_check_ins_every_five_minutes(self):
        self.turn_on()
        start = self.t
        self.run_for(299)
        self.assertEqual(len(self.beats()), 1)
        self.run_for(1)
        self.assertEqual(len(self.beats()), 2)
        self.run_for(3600)
        times = [s['seq'] / 1000 for s in self.beats()]
        gaps = {round(b - a) for a, b in zip(times, times[1:])}
        self.assertEqual(gaps, {300})
        self.assertAlmostEqual(times[0], start, delta=0.01)

    def test_jitter_stays_within_thirty_seconds(self):
        self.alarm = self.make(jitter=None)
        self.turn_on()
        self.run_for(6 * 3600)
        times = [s['seq'] / 1000 for s in self.beats()]
        gaps = [b - a for a, b in zip(times, times[1:])]
        self.assertTrue(all(270 <= g <= 335 for g in gaps), gaps)
        self.assertGreater(max(gaps) - min(gaps), 5)  # jittered, not a fixed beat

    def test_a_state_change_checks_in_at_once_but_at_most_once_a_minute(self):
        self.turn_on()
        self.run_for(30)
        self.ctx['verdict'] = 'offline'
        self.run_for(5)
        self.assertEqual(len(self.beats()), 1)  # the previous check-in was 35 s ago
        self.run_for(30)
        self.assertEqual(self.beats()[-1]['state'], 'stopped')
        self.assertEqual(len(self.beats()), 2)
        self.ctx['verdict'] = 'earning'
        self.run_for(10)
        self.assertEqual(len(self.beats()), 2)
        self.run_for(60)
        self.assertEqual(self.beats()[-1]['state'], 'earning')

    def test_a_stall_checks_in_at_once(self):
        """A gap in the loop without a sleep (kern.sleeptime is older than the loop's last
        pass): the process stalled or the clock jumped, so it checks in at once, as before."""
        self.turn_on()
        self.run_for(20)
        self.t += 3 * 3600  # the loop didn't run; the Mac didn't sleep
        self.alarm.tick()
        self.assertEqual(len(self.beats()), 2)
        self.assertIsNone(self.alarm.run['asleep'])

    def test_an_unreadable_sleep_time_counts_as_a_stall(self):
        self.turn_on()
        self.run_for(20)
        self.sleeptime = None
        self.t += 600
        self.alarm.tick()
        self.assertEqual(len(self.beats()), 2)

    def test_a_backward_clock_step_keeps_the_schedule(self):
        """Review A N4: the wall clock goes back 20 minutes (a time zone or NTP fix). The
        next check-in still comes about 5 minutes after the last one, not 25."""
        self.turn_on()
        first = self.t
        self.run_for(20)
        self.t -= 1200  # on the new clock, the first check-in was at first - 1200
        while len(self.beats()) < 2 and self.t < first + 600:
            self.t += 5
            self.alarm.tick()
        self.assertEqual(len(self.beats()), 2)
        self.assertAlmostEqual(self.t - (first - 1200), 300, delta=10)
        row = self.worker.rows[self.alarm.saved['id']]
        self.assertEqual(row['seq'], self.beats()[1]['seq'])  # sequence numbers still grow

    def test_a_regular_check_in_never_overtakes_a_lifecycle_one(self):
        """Review A N3: a regular check-in prepared after a sleep check-in (another thread)
        would carry a later sequence number and "earning" with a deadline: none is sent."""
        self.turn_on()
        self.root = {'sleepReason': 'Software Sleep', 'lidClosed': False}
        self.alarm.lifecycle('will-sleep')
        n = len(self.beats())
        self.assertFalse(self.alarm._beat(self.t, copy.deepcopy(self.ctx)))  # a late regular one
        self.assertEqual(len(self.beats()), n)
        row = self.worker.rows[self.alarm.saved['id']]
        self.assertEqual((row['state'], row['due']), ('sleeping-soon', None))

    def test_did_wake_checks_in_at_once(self):
        self.turn_on()
        self.run_for(20)
        self.alarm.lifecycle('did-wake')
        self.assertEqual(len(self.beats()), 1)  # scheduled, not sent on the caller's thread
        self.t += 1
        self.alarm.tick()
        self.assertEqual(len(self.beats()), 2)

    def test_failures_back_off_then_the_regular_schedule(self):
        self.turn_on()
        self.worker.replies = [(None, None, {})] * 8
        self.run_for(300)
        failed = [self.t]
        self.assertEqual(len(self.beats()), 2)
        for _ in range(6):
            count = len(self.beats())
            before = self.t
            while len(self.beats()) == count:
                self.run_for(5)
            failed.append(self.t)
        gaps = [round(b - a) for a, b in zip(failed, failed[1:])]
        self.assertEqual(gaps, [30, 60, 120, 240, 300, 300])
        view = self.alarm.status()
        self.assertEqual(view['problem']['code'], 'unreachable')
        self.worker.replies = []
        self.run_for(300)
        self.assertIsNone(self.alarm.status()['problem'])

    def test_retry_after_on_429_and_a_paused_website(self):
        self.turn_on()
        self.worker.replies = [(429, {'message': 'Too many requests.'}, {'Retry-After': '90'})]
        self.run_for(300)
        n = len(self.beats())
        self.run_for(85)
        self.assertEqual(len(self.beats()), n)
        self.run_for(5)
        self.assertEqual(len(self.beats()), n + 1)
        self.worker.replies = [(503, {'message': 'Outside alarm paused'}, {'Retry-After': '7200'})]
        self.run_for(300)
        view = self.alarm.status()
        self.assertEqual(view['problem']['code'], 'paused')
        n = len(self.beats())
        self.run_for(3595)
        self.assertEqual(len(self.beats()), n)  # at most an hour between tries
        self.run_for(5)
        self.assertEqual(len(self.beats()), n + 1)

    def test_an_invalid_request_pauses_an_hour(self):
        self.turn_on()
        self.worker.replies = [(400, {'message': 'Invalid request'}, {})]
        self.run_for(300)
        n = len(self.beats())
        self.assertEqual(self.alarm.status()['problem']['code'], 'update')
        self.run_for(3595)
        self.assertEqual(len(self.beats()), n)
        self.run_for(5)
        self.assertEqual(len(self.beats()), n + 1)

    def test_unknown_alarm_registers_again_at_most_hourly(self):
        self.turn_on()
        alarm_id = self.alarm.saved['id']
        self.worker.rows.clear()  # the website's 30-day cleanup
        self.run_for(305)
        self.assertEqual(len(self.calls('register')), 2)
        self.assertEqual(self.alarm.saved['id'], alarm_id)  # same credentials
        self.assertEqual(self.beats()[-1]['id'], alarm_id)
        self.assertIn(alarm_id, self.worker.rows)
        self.worker.rows.clear()
        self.run_for(900)
        self.assertEqual(len(self.calls('register')), 2)  # not again within the hour

    def test_rejected_credentials_get_new_ones_once_then_an_error(self):
        """The website's own 403 (its JSON error): the old ID is deleted first (Review A B2),
        then new credentials register; rejected again, it stops with the credentials line."""
        self.turn_on()
        old = self.alarm.saved['id']
        self.worker.rows[old]['secret'] = sha('someone else')
        self.run_for(305)
        self.assertNotEqual(self.alarm.saved['id'], old)
        routes = [(e[1], e[2]['id']) for e in self.worker.log[-3:]]
        new = self.alarm.saved['id']
        self.assertEqual(routes, [('delete', old), ('register', new), ('beat', new)])
        self.assertEqual(self.alarm.saved['deletions'], [])  # "not ours": forgotten
        self.worker.rows[new]['secret'] = sha('someone else again')
        self.run_for(300)  # rejected again after an accepted check-in: new credentials again
        newer = self.alarm.saved['id']
        self.assertNotIn(newer, (old, new))
        self.assertEqual([d['id'] for d in self.alarm.saved['deletions']], [new])
        # The DELETE of `new` goes first, then the registration of `newer` is refused: stop.
        refused = {'message': 'Request could not be accepted'}
        self.worker.replies = [(204, None, {}), (403, refused, {})]
        self.run_for(10)
        self.assertEqual(self.alarm.status()['problem']['code'], 'credentials')
        self.assertEqual(
            self.alarm.status()['problem']['text'],
            'The website no longer accepts this Mac’s check-ins. Turn offline notices off and on '
            'again.',
        )
        n = len(self.worker.log)
        self.run_for(3600)
        self.assertEqual(len(self.worker.log), n)  # stops until turned on again

    def test_a_renewal_deletes_the_old_row_so_it_cannot_send_a_notice(self):
        """Review A B2: the old ID's row was armed when the website refused it. It is deleted
        before the new ID checks in, so no "is offline" arrives while the Mac is fine."""
        self.turn_on()
        old = self.alarm.saved['id']
        self.run_for(60)
        self.worker.replies = [(401, {'message': 'Unauthorized'}, {})]
        self.run_for(300)
        self.assertNotIn(old, self.worker.rows)
        self.assertIn(self.alarm.saved['id'], self.worker.rows)
        for _ in range(12):  # an hour of regular check-ins under the new ID
            self.run_for(300)
            self.worker.sweep()
        self.assertEqual(self.worker.pushes, [])

    def test_a_firewall_page_or_a_missing_route_backs_off_like_a_server_error(self):
        """Review A B2: a 401, 403 or 404 that isn't the website's own JSON answer (a WAF or
        bot check page, a route gone missing) keeps the credentials and backs off."""
        self.turn_on()
        alarm_id = self.alarm.saved['id']
        for status in (403, 401, 404):
            with self.subTest(status=status):
                self.worker.replies = [(status, None, {})]  # an HTML page: no JSON body
                self.alarm.run['beatNow'] = True
                self.alarm.tick()
                self.assertEqual(self.alarm.saved['id'], alarm_id)
                self.assertTrue(self.alarm.saved['registered'])
                self.assertEqual(self.alarm.saved['deletions'], [])
                self.assertEqual(self.alarm.status()['problem']['code'], 'server')
                self.run_for(60)  # the retry (30 s) is accepted
                self.assertIsNone(self.alarm.status()['problem'])
        self.assertEqual(len(self.calls('register')), 1)

    def silence(self, seconds):
        self.t += seconds
        self.worker.sweep()

    def test_a_register_404_says_the_website_has_no_offline_notices_yet(self):
        """Review A N5: the website doesn't offer them (Andrew's personal build before the
        production Worker exists): a problem line, and another try an hour later."""
        self.worker.replies = [(404, None, {})]
        self.alarm.enable(True)
        self.alarm.tick()
        view = self.alarm.status()
        self.assertEqual(view['phase'], 'starting')
        self.assertEqual(view['problem']['code'], 'unavailable')
        self.assertEqual(
            view['problem']['text'],
            'bloomformac.com doesn’t offer offline notices yet. BloomGauge tries again later.',
        )
        self.run_for(3595)
        self.assertEqual(len(self.calls('register')), 1)
        self.run_for(5)
        self.assertEqual(len(self.calls('register')), 2)
        view = self.alarm.status()
        self.assertEqual((view['phase'], view['problem']), ('on', None))

    def test_full_is_read_from_retry_after_never_from_the_message(self):
        """OFFLINE-NOTICE-SPEC 7: only status codes, headers and JSON fields matter."""
        full = {'message': 'Offline notices are full'}
        self.worker.replies = [(429, full, {'Retry-After': '60'})]
        self.alarm.enable(True)
        self.alarm.tick()
        self.assertIsNone(self.alarm.status()['problem'])
        self.run_for(60)
        self.alarm.disable()
        self.alarm.tick()
        self.worker.replies = [(429, {'message': 'Try later'}, {'Retry-After': '7200'})]
        self.alarm.enable(True)
        self.alarm.tick()
        problem = self.alarm.status()['problem']
        self.assertEqual(problem['code'], 'full')
        self.assertEqual(
            problem['text'], 'The website can’t take more Macs right now. Try again later.'
        )

    def test_three_stale_answers_move_past_the_websites_sequence(self):
        self.turn_on()
        row = self.worker.rows[self.alarm.saved['id']]
        row['seq'] = int((self.t + 86400) * 1000)  # this Mac's clock went back a day
        self.run_for(900)
        self.assertEqual(sum(1 for b in self.beats()[1:] if b['seq'] <= row['seq']), 3)
        self.run_for(10)
        last = self.beats()[-1]
        self.assertGreater(last['seq'], int((self.t + 86400 - 950) * 1000))
        self.assertEqual(row['seq'], last['seq'])  # accepted

    def test_too_large_goes_again_at_once_without_context_then_with_fewer_phones(self):
        self.add_phone()
        self.add_phone()
        self.turn_on()
        self.worker.replies = [(413, {'message': 'Request too large'}, {})]
        self.alarm.lifecycle('will-sleep')
        refused, retried = self.beats()[-2:]
        self.assertIn('contextEnvelopes', refused)
        self.assertNotIn('contextEnvelopes', retried)  # the same check-in, at once
        self.assertEqual((retried['state'], retried['expectWithinSec']), ('sleeping-soon', 0))
        self.alarm.lifecycle('did-wake')
        self.alarm.run['refresh'] = True  # a new standing set goes up with the next check-in
        self.worker.replies = [(413, {'message': 'Request too large'}, {})]
        self.run_for(5)
        big, small = self.beats()[-2:]
        self.assertEqual((len(big['envelopes']), len(small['envelopes'])), (3, 2))
        self.assertEqual(self.worker.rows[self.alarm.saved['id']]['seq'], small['seq'])
        self.assertIsNone(self.alarm.status()['problem'])

    def test_a_whole_request_400_for_sealed_alerts_checks_in_without_them_for_an_hour(self):
        self.turn_on()
        self.worker.replies = [(400, {'message': 'Invalid request'}, {})]
        self.alarm.lifecycle('will-sleep')  # its context set is refused with the whole request
        refused, bare = self.beats()[-2:]
        self.assertIn('contextEnvelopes', refused)
        self.assertFalse({'envelopes', 'contextEnvelopes'} & set(bare))
        self.assertEqual((bare['state'], bare['expectWithinSec']), ('sleeping-soon', 0))
        self.assertEqual(self.worker.rows[self.alarm.saved['id']]['seq'], bare['seq'])
        self.assertEqual(self.alarm.status()['problem']['code'], 'rejected')
        self.alarm.lifecycle('did-wake')
        self.alarm.run['refresh'] = True
        self.run_for(3500)
        sealed = {'envelopes', 'contextEnvelopes'}
        self.assertFalse(any(sealed & set(b) for b in self.beats()[-11:]))
        self.run_for(400)  # the hour is over: sealed again, and the notice clears
        self.assertIn('envelopes', self.beats()[-1])
        self.assertIsNone(self.alarm.status()['problem'])

    def test_the_kill_switch_pauses_check_ins_and_tests_and_alerts_resume_within_65_min(self):
        self.turn_on()
        self.worker.mode = 'off'
        self.run_for(300)
        view = self.alarm.status()
        self.assertEqual(view['problem']['code'], 'paused')
        self.assertEqual(view['problem']['retryAt'], self.t + 3600)
        self.assertIsNone(view['resumeBy'])
        self.alarm.test()
        self.run_for(5)
        test = self.alarm.status()['test']
        self.assertIn('paused while BloomGauge’s website is under maintenance', test['error'])
        n = len(self.beats())
        self.run_for(3590)
        self.assertEqual(len(self.beats()), n)  # at most once an hour while paused
        self.worker.mode = 'on'
        self.run_for(5)
        view = self.alarm.status()
        self.assertIsNone(view['problem'])
        self.assertEqual(view['resumeBy'], self.t + 65 * 60)
        self.run_for(65 * 60, step=30)
        self.assertIsNone(self.alarm.status()['resumeBy'])

    def test_turning_off_still_deletes_while_the_website_is_paused(self):
        self.turn_on()
        self.worker.mode = 'off'
        self.alarm.disable()
        self.alarm.tick()
        self.assertEqual(self.alarm.status()['phase'], 'off')
        self.assertEqual(self.worker.rows, {})

    def test_a_stale_reply_still_sets_the_clock_offset(self):
        self.turn_on()
        stale = {'status': 'stale', 'lastSeq': 1, 'serverTime': self.t + 400}
        self.worker.replies = [(200, stale, {})]
        self.run_for(300)
        self.assertAlmostEqual(self.alarm.run['offset'], 100, delta=1)

    def test_refused_alerts_are_sealed_again_and_named_when_it_repeats(self):
        self.turn_on()
        ref = self.beats()[0]['envelopes'][0]['ref']
        problem = {'ref': ref, 'status': 'rejected', 'reason': 'BadJwtToken', 'code': 403}

        def refused():
            envelopes = {'count': 1, 'expiresAt': None, 'refresh': True, 'problems': [problem]}
            reply = {'status': 'ok', 'serverTime': self.t, 'dueAt': self.t + 1230}
            return 200, {**reply, 'envelopes': envelopes, 'incident': None}, {}

        self.worker.replies = [refused()]
        self.run_for(300)
        self.assertIsNone(self.alarm.status()['problem'])  # once: sealed again quietly
        self.worker.replies = [refused()]
        self.run_for(300)
        self.assertIn('envelopes', self.beats()[-1])
        view = self.alarm.status()
        self.assertEqual(view['problem']['code'], 'rejected')
        self.assertTrue(view['problem']['text'].endswith('(BadJwtToken)'))
        self.run_for(300)  # a clean new set
        self.assertIsNone(self.alarm.status()['problem'])


class PlanTests(unittest.TestCase):
    now = T0

    def check(self, ctx, lifecycle, expected, settings=None):
        self.assertEqual(plan(ctx, lifecycle, settings or {}, self.now), expected)

    def test_deliberate_quiet_says_so_and_unexpected_quiet_alarms(self):
        base = {'verdict': 'earning'}
        sleep = lambda kind: {'event': 'will-sleep', 'kind': kind}
        quit = lambda reason: {'event': 'will-quit', 'reason': reason}
        cases = [
            (base, None, ('earning', 330, None)),
            ({'verdict': 'base_only'}, None, ('earning', 330, None)),
            ({'verdict': 'offline'}, None, ('stopped', 330, None)),
            ({'verdict': 'not_eligible'}, None, ('stopped', 330, None)),
            ({'verdict': 'unknown'}, None, ('ready', 330, None)),
            ({'verdict': 'asleep'}, None, ('ready', 330, None)),
            ({'verdict': 'paused'}, None, ('paused', None, None)),
            ({}, None, ('ready', 330, None)),
            ({'earningNow': True}, None, ('earning', 330, None)),
            ({'scope': 'stopped', 'verdict': 'earning'}, None, ('paused', None, None)),
            ({'scope': 'stopped', 'scheduleUntil': self.now + 7200}, None, ('paused', 7200, None)),
            ({'scope': 'stopped', 'scheduleUntil': self.now + 9e5}, None, ('paused', 86400, None)),
            (base, quit('user'), ('shutting-down', None, None)),
            (base, quit('shutdown'), ('shutting-down', None, None)),
            (base, quit('logout'), ('shutting-down', None, None)),
            (base, quit('restart'), ('shutting-down', 900, 'restart')),
            (base, quit('update'), ('updating', 600, 'update')),
            (base, {'event': 'will-power-off'}, ('shutting-down', 900, 'restart')),
            (base, {'event': 'terminated'}, ('shutting-down', 330, None)),
            (base, sleep('deliberate'), ('sleeping-soon', None, None)),
            (base, sleep('lid'), ('sleeping-soon', 0, 'lid')),
            (base, sleep('battery'), ('sleeping-soon', 0, 'battery')),
            (base, sleep('thermal'), ('sleeping-soon', 0, 'thermal')),
            (base, sleep('idle'), ('sleeping-soon', 0, 'sleep')),
            (base, sleep('unknown'), ('sleeping-soon', 0, 'sleep')),
        ]
        for ctx, lifecycle, expected in cases:
            with self.subTest(ctx=ctx, lifecycle=lifecycle):
                self.check(ctx, lifecycle, expected)
                state, expect, _ = expected
                self.assertTrue(expect is not None or state in gh.QUIET_STATES)

    def test_deliberate_quiet_comes_first_and_lifecycle_events_only_lengthen_it(self):
        """Review A2: a pause (no deadline) or Darkbloom's schedule (until its window) is
        decided first; a sleep, power off or quit may only lengthen it, and a paused Mac's
        silence gets no context notice ("went to sleep ... isn't earning" would be wrong)."""
        paused = {'scope': 'stopped', 'verdict': 'earning'}
        darkbloom_pause = {'verdict': 'paused'}
        window = {'scope': 'stopped', 'scheduleUntil': self.now + 7200}
        soon = {'scope': 'stopped', 'scheduleUntil': self.now + 120}
        sleep = lambda kind: {'event': 'will-sleep', 'kind': kind}
        quit = lambda reason: {'event': 'will-quit', 'reason': reason}
        cases = [
            (paused, sleep('idle'), ('sleeping-soon', None, None)),
            (paused, sleep('lid'), ('sleeping-soon', None, None)),
            (paused, sleep('battery'), ('sleeping-soon', None, None)),
            (paused, sleep('deliberate'), ('sleeping-soon', None, None)),
            (darkbloom_pause, sleep('lid'), ('sleeping-soon', None, None)),
            (paused, quit('restart'), ('shutting-down', None, None)),
            (paused, quit('update'), ('paused', None, None)),  # 'updating' can't be open-ended
            (paused, quit('user'), ('shutting-down', None, None)),
            (paused, {'event': 'will-power-off'}, ('shutting-down', None, None)),
            (paused, {'event': 'terminated'}, ('shutting-down', None, None)),
            (window, sleep('lid'), ('sleeping-soon', 7200, None)),
            (window, sleep('idle'), ('sleeping-soon', 7200, None)),
            (window, sleep('deliberate'), ('sleeping-soon', None, None)),
            (window, quit('update'), ('updating', 7200, None)),
            (window, quit('restart'), ('shutting-down', 7200, None)),
            (soon, quit('restart'), ('shutting-down', 900, None)),  # longer: the restart's
            (soon, sleep('lid'), ('sleeping-soon', 120, None)),
            (window, None, ('paused', 7200, None)),
        ]
        for ctx, lifecycle, expected in cases:
            with self.subTest(ctx=ctx, lifecycle=lifecycle):
                self.check(ctx, lifecycle, expected)
                state, expect, _ = expected
                self.assertTrue(expect is not None or state in gh.QUIET_STATES)

    def test_lid_alert_off_and_snooze(self):
        self.check({}, {'event': 'will-sleep', 'kind': 'lid'}, ('sleeping-soon', None, None),
                   {'lidAlert': False})  # fmt: skip
        snoozed = {'snoozeUntil': self.now + 3600}
        self.check({'verdict': 'earning'}, None, ('earning', 3600, None), snoozed)
        self.check({'verdict': 'paused'}, None, ('paused', None, None), snoozed)
        over = {'snoozeUntil': self.now - 1}
        self.check({'verdict': 'earning'}, None, ('earning', 330, None), over)
        self.check({}, None, ('ready', 86400, None), {'snoozeUntil': self.now + 3e5})

    def test_sleep_reasons(self):
        self.assertEqual(sleep_kind('Software Sleep'), 'deliberate')
        self.assertEqual(sleep_kind('Power Button Sleep', True), 'deliberate')
        self.assertEqual(sleep_kind('Clamshell Sleep'), 'lid')
        self.assertEqual(sleep_kind('Idle Sleep', True), 'lid')
        self.assertEqual(sleep_kind('Low Power Sleep'), 'battery')
        self.assertEqual(sleep_kind('Thermal Emergency Sleep'), 'thermal')
        self.assertEqual(sleep_kind('Idle Sleep', False), 'idle')
        self.assertEqual(sleep_kind(None, None, {'onBattery': True, 'percent': 2}), 'battery')
        self.assertEqual(sleep_kind(None, None, {'onBattery': True, 'percent': 40}), 'unknown')
        self.assertEqual(sleep_kind('Maintenance Sleep'), 'unknown')

    def test_a_stale_sleep_reason_falls_back_to_the_lid_and_battery(self):
        """Review A N9: read at will-sleep, a DarkWake's own reason is the previous sleep's
        (73 of 73 of Andrew's sleeps followed one); so is a lid sleep with the lid open."""
        self.assertEqual(sleep_kind('Maintenance Sleep', True), 'lid')
        self.assertEqual(sleep_kind('Sleep Service Back to Sleep', False), 'unknown')
        low = {'onBattery': True, 'percent': 1}
        self.assertEqual(sleep_kind('Maintenance Sleep', False, low), 'battery')
        self.assertEqual(sleep_kind('Clamshell Sleep', False), 'unknown')  # the lid is open
        # A closed lid that sleeps this Mac is the cause, whatever an older reason says ...
        self.assertEqual(sleep_kind('Software Sleep', True, lid_sleeps=True), 'lid')
        # ... but with a display keeping it awake, the sleep someone chose stands.
        self.assertEqual(sleep_kind('Software Sleep', True, lid_sleeps=False), 'deliberate')
        self.assertEqual(sleep_kind('Clamshell Sleep', True, lid_sleeps=True), 'lid')

    def test_quiet_hours_only_when_notices_wait_for_them(self):
        """hold: settings.duringQuiet is False (the default)."""
        hours = {'enabled': True, 'start': '22:00', 'end': '07:00'}
        self.assertIsNone(quiet_setting(hours, False, self.now))
        value = quiet_setting(hours, True, self.now)
        self.assertEqual((value['start'], value['end']), (1320, 420))
        self.assertEqual(value['tzOffsetMin'], gh.utc_offset_minutes(self.now))
        self.assertIsNone(quiet_setting({**hours, 'enabled': False}, True, self.now))
        long_day = {**hours, 'start': '08:00', 'end': '21:00'}  # 13 h: too long to hold
        self.assertIsNone(quiet_setting(long_day, True, self.now))
        twelve = {**hours, 'start': '19:00', 'end': '07:00'}
        self.assertIsNotNone(quiet_setting(twelve, True, self.now))

    def test_a_hold_until_the_quiet_hours_end_is_told_from_the_hourly_limit(self):
        quiet = {'start': 1320, 'end': 420, 'tzOffsetMin': 0}
        seven = time.mktime((2026, 9, 29, 7, 0, 0, 0, 0, -1))  # local 7:00 AM
        self.assertTrue(gh.held_for_quiet(seven, quiet))
        self.assertTrue(gh.held_for_quiet(seven + 60, quiet))
        self.assertFalse(gh.held_for_quiet(seven + 3600, quiet))
        self.assertFalse(gh.held_for_quiet(seven, None))  # no quiet hours sent: the hour limit
        before_midnight = time.mktime((2026, 9, 29, 23, 59, 0, 0, 0, -1))
        self.assertTrue(gh.held_for_quiet(before_midnight, {**quiet, 'end': 0}))


class ContextWiringTests(unittest.TestCase):
    """collector_context with the final Wave 1 modules (not stand-ins): the check-in's state
    comes from G3's verdict (stall_signal, never computed here) and G1's scope, so a user's stop
    and Darkbloom's availability schedule are deliberate quiet, an unexplained offline Mac isn't
    (G7 design §4.2)."""

    def setUp(self):
        import guardian_modes

        self.gm = guardian_modes
        with guardian_modes._latest_lock:
            self.saved_latest = dict(guardian_modes._latest)
            guardian_modes._latest.clear()
        self.now = T0

    def tearDown(self):
        with self.gm._latest_lock:
            self.gm._latest.clear()
            self.gm._latest.update(self.saved_latest)

    def collector(self, code, settings=None):
        verdict = SimpleNamespace(stall_signal=lambda now: {'code': code} if code else None)
        optimizer = SimpleNamespace(
            lock=threading.RLock(),
            raw={},
            state=dict(settings or {'mode': 'observe'}),
            guardian_verdict=verdict,
        )
        return SimpleNamespace(
            account=ACCOUNT,
            optimizer=optimizer,
            guardian_verdict=verdict,
            power=None,
            machines=SimpleNamespace(name='Studio Mac'),
            notify_settings=SimpleNamespace(get=lambda: {'quietHours': {'enabled': False}}),
        )

    def state(self, collector):
        ctx = gh.collector_context(collector, self.now)
        return ctx, plan(ctx, None, gh._default_settings(), self.now)

    def test_the_verdict_and_scope_decide_the_state(self):
        ctx, planned = self.state(self.collector('offline'))
        self.assertEqual(ctx['scope'], 'manual')  # Keep this Mac earning in Manual
        self.assertEqual(planned, ('stopped', 330, None))  # nobody paused it: alarm on silence
        ctx, planned = self.state(self.collector('earning'))
        self.assertEqual(planned, ('earning', 330, None))

    def test_a_users_stop_is_deliberate_quiet(self):
        with self.gm._latest_lock:
            self.gm._latest.update(online=False, disabled=True, stopped=True)
        ctx, planned = self.state(self.collector('offline'))
        self.assertEqual(ctx['scope'], 'stopped')
        self.assertEqual(planned, ('paused', None, None))  # no deadline: never alarms

    def test_darkbloom_s_availability_schedule_waits_for_its_window(self):
        until = self.now + 7200
        with self.gm._latest_lock:
            self.gm._latest.update(
                online=False, off={'until': until, 'windows': 'Mon-Fri 09:00-17:00'}
            )
        ctx, planned = self.state(self.collector('offline'))
        self.assertEqual((ctx['scope'], ctx['scheduleUntil']), ('stopped', until))
        self.assertEqual(planned, ('paused', 7200, None))  # alarms only if not back by then

    def test_the_offline_notices_phone_switch(self):
        """offlinePhone: the Notifications list's Offline notices phone switch; absent (on)
        when notify_settings has no such kind."""
        c = self.collector('earning')
        self.assertNotIn('offlinePhone', gh.collector_context(c, self.now))
        for phone in (True, False):
            kinds = {'offline': {'mac': True, 'phone': phone}}
            settings = {'quietHours': {'enabled': False}, 'kinds': kinds}
            c.notify_settings = SimpleNamespace(get=lambda settings=settings: settings)
            self.assertIs(gh.collector_context(c, self.now)['offlinePhone'], phone)

        def broken():
            raise OSError('unreadable')

        c.notify_settings = SimpleNamespace(get=broken)
        self.assertNotIn('offlinePhone', gh.collector_context(c, self.now))

    def test_the_verdict_s_pause_and_a_stale_verdict(self):
        ctx, planned = self.state(self.collector('paused'))
        self.assertEqual(planned, ('paused', None, None))
        ctx, planned = self.state(self.collector(None))  # stale or absent: local reading
        self.assertNotIn('verdict', {k: v for k, v in ctx.items() if v is not None})
        self.assertEqual(planned, ('ready', 330, None))

    def test_the_real_stall_signal_shape(self):
        """GuardianVerdict.stall_signal's 'code' is what collector_context reads."""
        import guardian_verdict

        g = guardian_verdict.GuardianVerdict.__new__(guardian_verdict.GuardianVerdict)
        g.clock = lambda: self.now
        g.result = {
            'at': self.now - 30,
            'verdict': {'code': 'not_eligible', 'at': self.now - 30, 'minutes': 12},
            'ledger': {'accountShared': False},
        }
        collector = self.collector(None)
        collector.guardian_verdict = g
        ctx, planned = self.state(collector)
        self.assertEqual(ctx['verdict'], 'not_eligible')
        self.assertEqual(planned, ('stopped', 330, None))
        g.result['at'] = self.now - 3600  # stale: not used
        ctx, planned = self.state(collector)
        self.assertIsNone(ctx.get('verdict'))


class SealingTests(AlarmCase):
    phones = 5

    def test_sealed_alerts_open_only_on_the_phone_and_pass_the_websites_checks(self):
        self.turn_on()
        (beat,) = self.beats()
        sealed = beat['envelopes']
        self.assertEqual(len(sealed), 4)  # at most 4 phones, newest first
        endpoints = [e['endpoint'] for e in sealed]
        newest = sorted(
            self.push.state['subscriptions'].values(), key=lambda r: r['createdAt'], reverse=True
        )
        self.assertEqual(endpoints, [r['subscription']['endpoint'] for r in newest[:4]])
        self.assertEqual(len({e['ref'] for e in sealed}), 4)
        keys = set()
        for e in sealed:
            self.assertIsNone(self.worker.check_envelope(e, self.t))
            # An ordinary BloomGauge push (Andrew, Sep 29): Urgency normal, no Topic, and the
            # same 10-minute TTL as web_push.send_webpush (and the "back" note).
            self.assertEqual(
                e['headers'],
                {
                    'authorization': e['headers']['authorization'],
                    'content-encoding': 'aes128gcm',
                    'ttl': '600',
                    'urgency': 'normal',
                },
            )
            found = re.fullmatch(r'vapid t=([^,]+),k=(.+)', e['headers']['authorization'])
            token, key = found.groups()
            keys.add(key)
            claims = json.loads(unb64(token.split('.')[1]))
            self.assertEqual(claims['sub'], 'https://bloomgauge.io')
            self.assertEqual(claims['aud'], 'https://web.push.apple.com')
            self.assertEqual(claims['exp'], int(self.t) + 22 * 3600)
            body = unb64(e['body'])
            self.assertLessEqual(len(body), 4096)
            payload = decrypt(body, self.keys[e['endpoint']])
            self.assertEqual(set(payload), {'title', 'body', 'tag', 'screen'})
            self.assertEqual(payload['title'], 'BloomGauge · Studio Mac is offline')
            self.assertEqual(
                payload['body'],
                'Studio Mac stopped checking in with BloomGauge. It may be asleep, unplugged, '
                'crashed or without internet, so it may not be earning. You’ll get a note when '
                'it’s back.',
            )
            self.assertLessEqual(len(payload['title']), 60)
            self.assertLessEqual(len(payload['body']), 240)
            self.assertEqual(payload['tag'], 'bloom-switch-' + self.alarm.saved['tag'])
            self.assertEqual(payload['screen'], 'overview')
            self.assertEqual(self.alarm.saved['refs'][e['ref']][:8], e['ref'])
        self.assertEqual(len(keys), 1)  # one VAPID key for the whole set
        self.assertEqual(keys.pop(), self.push.state['publicKey'])

    def test_the_vapid_sub_is_the_origin_py_vapid_accepts(self):
        # web_push.validate_contact (next-45 acd5db4) reduces an https contact to its origin;
        # BK Release sets ALARM_VAPID_SUB to the same value.
        self.assertEqual(gh.CONTACT, 'https://bloomgauge.io')
        libraries()
        from py_vapid import Vapid, _check_sub

        self.assertTrue(_check_sub(gh.CONTACT))
        vapid = Vapid.from_pem(self.push.state['privateKey'].encode())
        self.assertEqual(vapid.conf, {})  # strict, as the app signs
        claims = {'aud': 'https://web.push.apple.com', 'exp': int(self.t) + 3600, 'sub': gh.CONTACT}
        self.assertTrue(vapid.sign(claims)['Authorization'].startswith('vapid t='))

    def test_a_ciphertext_fails_with_other_keys(self):
        self.turn_on()
        e = self.beats()[0]['envelopes'][0]
        other = next(k for endpoint, k in self.keys.items() if endpoint != e['endpoint'])
        with self.assertRaises(Exception):
            decrypt(unb64(e['body']), other)

    def test_tokens_are_reused_until_under_14_hours_then_signed_again(self):
        self.turn_on()
        first = self.beats()[0]['envelopes'][0]['headers']['authorization']
        self.run_for(7 * 3600, step=30)
        self.assertEqual(len([b for b in self.beats() if 'envelopes' in b]), 1)
        self.run_for(2 * 3600, step=30)  # 9 h after sealing: 13 h left
        resealed = [b for b in self.beats() if 'envelopes' in b]
        self.assertEqual(len(resealed), 2)
        second = resealed[1]['envelopes'][0]['headers']['authorization']
        self.assertNotEqual(first, second)
        sealer = self.alarm.sealer
        self.assertEqual(len(sealer.tokens), 1)

    def test_a_new_phone_or_name_seals_the_standing_alert_again(self):
        self.turn_on()
        self.run_for(300)
        self.assertNotIn('envelopes', self.beats()[-1])
        self.ctx['name'] = 'Attic'
        self.run_for(300)
        last = self.beats()[-1]
        endpoint = last['envelopes'][0]['endpoint']
        payload = decrypt(unb64(last['envelopes'][0]['body']), self.keys[endpoint])
        self.assertEqual(payload['title'], 'BloomGauge · Attic is offline')

    def test_a_sealing_failure_keeps_the_websites_set_and_no_phone_clears_it(self):
        self.turn_on()
        self.alarm.sealer.seal = lambda *a, **k: ([], {}, None)
        self.alarm.run['refresh'] = True
        self.run_for(300)
        self.assertNotIn('envelopes', self.beats()[-1])
        self.assertEqual(len(self.worker.rows[self.alarm.saved['id']]['envelopes']), 4)
        del self.alarm.sealer.seal
        for record in list(self.push.state['subscriptions'].values()):
            self.push.unsubscribe(ACCOUNT, record['subscription']['endpoint'])
        self.run_for(300)
        self.assertEqual(self.beats()[-1]['envelopes'], [])
        view = self.alarm.status()
        self.assertEqual(view['problem']['code'], 'phones')
        self.assertFalse(view['phoneReady'])
        self.assertTrue(view['enabled'])  # still shown, so it can be turned off
        self.run_for(900)
        self.assertEqual(sum(1 for b in self.beats() if b.get('envelopes') == []), 1)  # once
        self.add_phone()
        self.run_for(300)
        self.assertEqual(len(self.beats()[-1]['envelopes']), 1)  # a phone again: sealed

    def test_the_default_name_reads_your_mac_and_long_names_fit(self):
        self.assertEqual(gh.mac_name('This Mac'), 'Your Mac')
        self.assertEqual(gh.mac_name('  '), 'Your Mac')
        title = gh.standing_payload('M' * 48, 'a' * 24)['title']
        self.assertLessEqual(len(title), 60)
        self.assertTrue(title.endswith('… is offline'))
        self.assertLessEqual(len(gh.standing_payload('M' * 48, 'a' * 24)['body']), 240)

    def test_the_context_alert_names_the_reason_and_time(self):
        self.turn_on()
        at = gh.clock_label(self.t)
        expected = {
            ('Clamshell Sleep', True): ('went to sleep', 'when its lid closed'),
            ('Low Power Sleep', False): ('went to sleep', 'when its battery ran out'),
            ('Thermal Emergency Sleep', False): ('went to sleep', 'because it got too hot'),
            ('Idle Sleep', False): ('went to sleep', 'hasn’t woken up, so it isn’t earning'),
        }
        for (reason, lid), (title, text) in expected.items():
            with self.subTest(reason=reason):
                self.root = {'sleepReason': reason, 'lidClosed': lid}
                self.alarm.lifecycle('will-sleep')
                beat = self.beats()[-1]
                self.assertEqual(beat['state'], 'sleeping-soon')
                self.assertEqual(beat['expectWithinSec'], 0)
                e = beat['contextEnvelopes'][0]
                self.assertIsNone(self.worker.check_envelope(e, self.t))
                payload = decrypt(unb64(e['body']), self.keys[e['endpoint']])
                self.assertIn(title, payload['title'])
                self.assertIn(text, payload['body'])
                self.assertIn(at, payload['body'])
                self.alarm.lifecycle('did-wake')
        self.root = {'sleepReason': 'Idle Sleep', 'lidClosed': False}
        self.battery = {'onBattery': True, 'percent': 23}
        self.alarm.lifecycle('will-sleep')
        e = self.beats()[-1]['contextEnvelopes'][0]
        opened = decrypt(unb64(e['body']), self.keys[e['endpoint']])
        self.assertIn('It was on battery at 23%.', opened['body'])
        self.alarm.lifecycle('did-wake')
        self.alarm.lifecycle('will-quit', 'update')
        beat = self.beats()[-1]
        self.assertEqual((beat['state'], beat['expectWithinSec']), ('updating', 600))
        e = beat['contextEnvelopes'][0]
        opened = decrypt(unb64(e['body']), self.keys[e['endpoint']])
        self.assertIn('started updating at', opened['body'])

    def test_the_test_reply_names_refusals_and_the_daily_cap(self):
        self.turn_on()
        refused = self.beats()[0]['envelopes'][0]['endpoint']
        self.worker.push_codes[refused] = 400
        self.alarm.test()
        self.run_for(5)
        test = self.alarm.status()['test']
        self.assertEqual((test['phones'], test['delivered'], test['refused']), (4, 3, 1))
        self.assertEqual((test['reason'], test['error']), ('BadJwtToken', None))
        self.worker.push_codes = {e: 400 for e in self.keys}
        self.t += 61
        self.alarm.test()
        self.run_for(5)
        test = self.alarm.status()['test']
        self.assertEqual((test['delivered'], test['refused']), (0, 4))
        self.assertEqual(test['error'], 'The website sent the test, but no phone accepted it.')
        self.worker.tests_today[(self.alarm.saved['id'], int(self.t // 86400))] = 10
        self.t += 61
        self.alarm.test()
        self.run_for(5)
        test = self.alarm.status()['test']
        midnight = (int(self.t // 86400) + 1) * 86400
        self.assertEqual(test['error'], 'The website’s daily test limit is reached.')
        self.assertAlmostEqual(test['retryAt'], midnight, delta=6)
        self.t += 61
        n = len(self.calls('test'))
        with self.assertRaisesRegex(ValueError, 'daily test limit is reached. Try again after'):
            self.alarm.test()
        self.assertEqual(len(self.calls('test')), n)  # refused on the Mac, no request
        self.t = midnight + 5
        self.alarm.test()  # a new day
        self.run_for(5)
        self.assertEqual(
            self.alarm.status()['test']['error'],
            'The website sent the test, but no phone accepted it.',
        )

    def test_the_test_notification_goes_through_the_website(self):
        self.turn_on()
        self.alarm.test()
        with self.assertRaisesRegex(ValueError, 'Wait a minute'):
            self.alarm.test()
        self.run_for(5)
        (call,) = self.calls('test')
        self.assertEqual(set(call[2]), {'schema', 'id', 'envelopes'})
        for e in call[2]['envelopes']:
            self.assertNotIn('topic', e['headers'])
            self.assertEqual((e['headers']['ttl'], e['headers']['urgency']), ('600', 'normal'))
        payload = self.opened(self.worker.pushes[0])
        self.assertEqual(payload['title'], 'BloomGauge · test notification')
        self.assertEqual(
            payload['body'],
            'This is how BloomGauge tells you Studio Mac is offline. It came through BloomGauge’s '
            'website, so everything works.',
        )
        self.assertNotEqual(payload['tag'], 'bloom-switch-' + self.alarm.saved['tag'])
        test = self.alarm.status()['test']
        self.assertEqual(
            (test['pending'], test['phones'], test['delivered'], test['error']), (False, 4, 4, None)
        )

    def test_test_errors_name_no_alarm(self):
        self.turn_on()
        for status, error in (
            (413, 'The test notification was too large for the website.'),
            (404, 'The website doesn’t know this Mac’s check-ins yet. Try again in a minute.'),
        ):
            with self.subTest(status=status):
                self.run_for(61)  # a test a minute at most; no check-in due meanwhile
                self.worker.replies = [(status, {'message': 'x'}, {})]
                self.alarm.test()
                self.run_for(5)
                self.assertEqual(self.alarm.status()['test']['error'], error)

    def test_the_phone_switch_off_seals_nothing_and_clears_the_websites_set(self):
        """OFFLINE-NOTICE-SPEC 5: with Phone off for Offline notices the Mac seals nothing: an
        empty set clears the website's copy (it has nothing to send), once; the test and Turn
        on are refused; the card says why. On again, the notices are sealed again."""
        self.turn_on()
        row = self.worker.rows[self.alarm.saved['id']]
        self.assertEqual(len(row['envelopes']), 4)
        self.ctx['offlinePhone'] = False
        self.run_for(65)  # a changed switch checks in within a minute
        self.assertEqual(self.beats()[-1]['envelopes'], [])
        self.assertEqual(row['envelopes'], [])
        view = self.alarm.status()
        self.assertIs(view['phoneSwitch'], False)
        self.assertTrue(view['phoneReady'])  # the phones themselves still get notifications
        self.assertEqual(view['problem']['code'], 'switch')
        self.assertEqual(
            view['problem']['text'],
            'Phone is off for Offline notices in Notifications, so no notice can reach your phone.',
        )
        with self.assertRaises(ValueError) as refused:
            self.alarm.test()
        self.assertEqual(str(refused.exception), view['problem']['text'])
        self.root = {'sleepReason': 'Clamshell Sleep', 'lidClosed': True}
        self.alarm.lifecycle('will-sleep')  # no context notice either
        self.assertNotIn('contextEnvelopes', self.beats()[-1])
        self.assertNotIn('envelopes', self.beats()[-1])
        self.alarm.lifecycle('did-wake')
        self.run_for(900)
        self.assertEqual(sum(1 for b in self.beats() if b.get('envelopes') == []), 1)  # once
        self.worker.sweep()
        self.t += 3600
        self.worker.sweep()
        self.assertEqual(self.worker.pushes, [])  # silent, but nothing to send
        self.alarm.tick()
        del self.ctx['offlinePhone']
        self.run_for(65)
        self.assertEqual(len(self.beats()[-1]['envelopes']), 4)
        self.assertIsNone(self.alarm.status()['problem'])


class AlarmFlowTests(AlarmCase):
    phones = 2

    def silence(self, seconds):
        self.t += seconds
        self.worker.sweep()

    def test_an_unexpected_silence_alarms_once_and_the_mac_says_it_is_back(self):
        self.turn_on()
        self.run_for(600)
        last_beat = self.t
        self.silence(330 + 900 - 1)
        self.assertEqual(self.worker.pushes, [])  # inside the grace: nothing
        self.silence(2)
        self.assertEqual(len(self.worker.pushes), 2)  # both phones
        payload = self.opened(self.worker.pushes[0])
        self.assertEqual(payload['title'], 'BloomGauge · Studio Mac is offline')
        self.silence(3600)
        self.assertEqual(len(self.worker.pushes), 2)  # one notice per incident
        self.alarm.tick()  # the process ran again (it hadn't slept): a check-in at once
        (note,) = self.alerts.sent
        self.assertEqual(note['kind'], 'offline')  # the Offline notices switches
        self.assertIs(note['urgent'], False)
        self.assertTrue(note['id'].startswith('alarm-back-'))
        self.assertEqual(note['title'], 'BloomGauge · Studio Mac is back')
        self.assertEqual(
            note['body'],
            'Back at %s after %s offline. You were notified at %s.'
            % (
                gh.clock_label(self.t),
                gh.duration_text(self.t - last_beat),
                gh.clock_label(last_beat + 1231),
            ),
        )
        incident = self.worker.rows[self.alarm.saved['id']]['incident']
        self.assertEqual(incident['state'], 'resolved')
        self.run_for(300)
        self.assertEqual(self.beats()[-1]['ack'], incident['id'])
        self.assertIsNone(self.worker.rows[self.alarm.saved['id']]['incident'])
        self.run_for(900)
        self.assertEqual(len(self.alerts.sent), 1)  # never twice
        self.assertNotIn('ack', self.beats()[-1])
        (entry,) = self.alarm.status()['incidents']
        self.assertEqual(entry['alertedAt'], last_beat + 1231)

    def test_a_deliberate_sleep_shutdown_or_quit_never_alarms(self):
        self.turn_on()
        for event, reason, root in (
            ('will-sleep', None, {'sleepReason': 'Software Sleep', 'lidClosed': False}),
            ('will-quit', 'shutdown', None),
            ('will-quit', 'user', None),
            ('will-quit', 'logout', None),
        ):
            with self.subTest(event=event, reason=reason):
                if root:
                    self.root = root
                self.alarm.lifecycle(event, reason)
                self.assertIsNone(self.beats()[-1]['expectWithinSec'])
                self.silence(86400)
                self.assertEqual(self.worker.pushes, [])
                self.alarm.lifecycle('did-wake')
                self.alarm.tick()
        self.assertEqual(self.alerts.sent, [])

    def test_paused_by_the_owner_never_alarms_and_the_schedule_waits_for_its_window(self):
        self.turn_on()
        self.ctx['scope'] = 'stopped'
        self.run_for(65)
        self.assertEqual(self.beats()[-1]['state'], 'paused')
        self.assertIsNone(self.beats()[-1]['expectWithinSec'])
        self.silence(86400)
        self.assertEqual(self.worker.pushes, [])
        self.alarm.tick()
        self.ctx['scheduleUntil'] = self.t + 7200
        self.run_for(65)
        self.assertEqual(self.beats()[-1]['expectWithinSec'], 7200 - 60)  # sent at +60 s
        self.silence(7200 - 65 + 900 - 5)
        self.assertEqual(self.worker.pushes, [])
        self.silence(10)
        self.assertEqual(len(self.worker.pushes), 2)  # not back when the window opened

    def test_a_lid_sleep_alarms_with_its_context_and_the_back_note_names_it(self):
        self.turn_on()
        self.run_for(120)
        self.root = {'sleepReason': 'Clamshell Sleep', 'lidClosed': True}
        slept = self.t
        self.alarm.lifecycle('will-sleep')
        self.silence(899)
        self.assertEqual(self.worker.pushes, [])
        self.silence(2)
        payload = self.opened(self.worker.pushes[0])
        expected = 'went to sleep at %s when its lid closed' % gh.clock_label(slept)
        self.assertIn(expected, payload['body'])
        self.silence(3 * 3600)
        self.alarm.lifecycle('did-wake')
        self.alarm.tick()
        (note,) = self.alerts.sent
        self.assertIn('offline (the lid was closed). You were notified at', note['body'])

    def test_lid_alerts_can_be_turned_off(self):
        self.turn_on(lidAlert=False)
        self.root = {'sleepReason': 'Clamshell Sleep', 'lidClosed': True}
        self.alarm.lifecycle('will-sleep')
        self.assertIsNone(self.beats()[-1]['expectWithinSec'])
        self.assertNotIn('contextEnvelopes', self.beats()[-1])
        self.silence(86400)
        self.assertEqual(self.worker.pushes, [])

    def test_an_update_alarms_only_if_bloomgauge_does_not_come_back(self):
        self.turn_on()
        self.alarm.lifecycle('will-quit', 'update')
        self.assertEqual(self.beats()[-1]['state'], 'updating')
        self.alarm.final()  # the collector's SIGTERM right after: nothing more
        self.assertEqual(len(self.beats()), 2)
        self.silence(600 + 900 - 1)
        self.assertEqual(self.worker.pushes, [])
        self.silence(2)
        payload = self.opened(self.worker.pushes[0])
        self.assertIn('started updating at', payload['body'])

    def test_an_unexplained_stop_and_a_restart(self):
        self.turn_on()
        self.alarm.final()
        beat = self.beats()[-1]
        self.assertEqual((beat['state'], beat['expectWithinSec']), ('shutting-down', 330))
        self.alarm.final()
        self.assertEqual(len(self.beats()), 2)  # once
        alarm = self.make()
        alarm.tick()
        alarm.lifecycle('will-power-off')
        beat = self.beats()[-1]
        self.assertEqual((beat['state'], beat['expectWithinSec']), ('shutting-down', 900))
        alarm.lifecycle('will-quit', 'shutdown')
        self.assertIsNone(self.beats()[-1]['expectWithinSec'])  # the quit says which
        self.silence(86400)
        self.assertEqual(self.worker.pushes, [])
        alarm.final()
        self.assertEqual(len(self.beats()), 5)

    def test_a_cancelled_sleep_or_quit_returns_to_the_regular_schedule(self):
        self.turn_on()
        self.alarm.lifecycle('will-sleep')
        self.run_for(85)
        self.assertEqual(self.beats()[-1]['state'], 'sleeping-soon')  # held: no regular beat
        self.run_for(10)
        self.assertEqual(self.beats()[-1]['state'], 'earning')  # it didn't sleep after all
        self.alarm.lifecycle('will-quit', 'update')
        self.run_for(125)
        self.assertEqual(self.beats()[-1]['state'], 'earning')  # the quit was cancelled
        self.alarm.final()  # a later unexplained stop still says so
        self.assertEqual(
            (self.beats()[-1]['state'], self.beats()[-1]['expectWithinSec']), ('shutting-down', 330)
        )

    def test_a_failed_quit_check_in_is_tried_once_more_at_the_final_stop(self):
        self.turn_on()
        self.worker.replies = [(None, None, {})] * 3
        self.alarm.lifecycle('will-quit', 'user')
        self.assertEqual(len(self.beats()), 2)
        self.alarm.final()
        self.alarm.final()
        self.assertEqual(len(self.beats()), 3)  # once more, not again
        self.assertIsNone(self.beats()[-1]['expectWithinSec'])  # still the person's quit

    def test_the_final_check_in_never_holds_up_quitting(self):
        self.turn_on()
        gate = threading.Event()
        self.addCleanup(gate.set)

        def stuck(*args):  # a name lookup on a dead network
            gate.wait(10)
            return None, None, {}

        self.alarm.transport = stuck
        started = time.monotonic()
        self.alarm.final()
        self.assertLess(time.monotonic() - started, gh.LIFECYCLE_TIMEOUT + 1.5)

    def test_no_second_quit_check_in_while_one_is_on_its_way(self):
        self.turn_on()
        gate, entered = threading.Event(), threading.Event()
        forward = self.worker.transport

        def slow(*args):
            entered.set()
            gate.wait(5)
            return forward(*args)

        self.alarm.transport = slow
        quitting = threading.Thread(target=self.alarm.lifecycle, args=('will-quit', 'user'))
        quitting.start()
        self.assertTrue(entered.wait(5))
        threading.Timer(0.3, gate.set).start()
        self.alarm.final()  # the collector's SIGTERM while the quit check-in is still out
        quitting.join(5)
        self.assertEqual(len(self.beats()), 2)
        self.assertIsNone(self.beats()[-1]['expectWithinSec'])

    def test_the_final_stop_lets_a_quit_check_in_on_its_way_finish(self):
        """Review A B1: SIGTERM lands while the Quit (or Shut Down) check-in is still on its
        way. final() waits for it (bounded) instead of letting the process exit mid-request,
        which left the website's "earning" deadline armed: a false notice 20 minutes later."""
        self.turn_on()
        entered = threading.Event()
        forward = self.worker.transport

        def slow(*args):
            entered.set()
            time.sleep(0.4)
            return forward(*args)

        self.alarm.transport = slow
        quitting = threading.Thread(target=self.alarm.lifecycle, args=('will-quit', 'shutdown'))
        quitting.start()
        self.assertTrue(entered.wait(5))
        started = time.monotonic()
        self.alarm.final()
        waited = time.monotonic() - started
        record = self.alarm.run['lifecycle']
        self.assertEqual((record['inflight'], record['sent']), (False, True))  # finished first
        self.assertLess(waited, gh.FINAL_JOIN + 0.5)
        quitting.join(5)
        row = self.worker.rows[self.alarm.saved['id']]
        self.assertEqual((row['state'], row['due']), ('shutting-down', None))
        self.assertEqual(len(self.beats()), 2)  # and no second one

    def test_a_quit_check_in_that_fails_on_its_way_is_tried_once_more(self):
        self.turn_on()
        entered = threading.Event()
        forward = self.worker.transport
        calls = []

        def flaky(*args):
            calls.append(args[1])
            if len(calls) == 1:
                entered.set()
                time.sleep(0.3)
                raise OSError('network down')
            return forward(*args)

        self.alarm.transport = flaky
        quitting = threading.Thread(target=self.alarm.lifecycle, args=('will-quit', 'user'))
        quitting.start()
        self.assertTrue(entered.wait(5))
        self.alarm.final()
        quitting.join(5)
        self.assertEqual(len(calls), 2)
        row = self.worker.rows[self.alarm.saved['id']]
        self.assertEqual((row['state'], row['due']), ('shutting-down', None))

    def test_a_lifecycle_check_in_has_one_deadline(self):
        """Review A N2: reading the sleep reason and sealing count against one deadline
        (LIFECYCLE_BUDGET from the request's arrival); the network gets what is left."""
        self.turn_on()
        timeouts = []
        forward = self.worker.transport

        def record(method, url, body, headers, timeout):
            timeouts.append(timeout)
            return forward(method, url, body, headers, timeout)

        def slow_root():
            time.sleep(0.6)
            return dict(self.root)

        self.alarm.transport = record
        self.alarm.system['root'] = slow_root
        self.alarm.lifecycle('will-sleep')
        (timeout,) = timeouts
        self.assertLessEqual(timeout, gh.LIFECYCLE_BUDGET - 0.6 + 0.05)
        self.assertGreaterEqual(timeout, gh.LIFECYCLE_MIN)
        # Late: still sent once (with the smallest timeout), but not again after a 413.
        self.alarm.lifecycle('did-wake')
        timeouts.clear()
        self.worker.replies = [(413, {'message': 'Request too large'}, {})]
        with mock.patch.object(gh, 'LIFECYCLE_BUDGET', 0.3):
            self.alarm.lifecycle('will-sleep')
        self.assertEqual(timeouts, [gh.LIFECYCLE_MIN])

    def test_a_restart_that_does_not_come_back_alarms_and_the_note_says_so(self):
        self.turn_on()
        self.alarm.lifecycle('will-quit', 'restart')
        started = self.t
        self.silence(900 + 900 + 1)
        payload = self.opened(self.worker.pushes[0])
        self.assertIn('restarted at %s' % gh.clock_label(started), payload['body'])
        self.boot = started + 2400
        self.silence(1200)
        alarm = self.make()
        alarm.tick()
        (note,) = self.alerts.sent
        self.assertIn('(the Mac restarted)', note['body'])

    def test_when_the_website_was_at_fault_the_note_apologises(self):
        self.turn_on()
        self.run_for(60)
        self.worker.replies = [(500, {'message': 'error'}, {})] * 12
        start = self.t
        self.run_for(1800)
        self.worker.sweep()
        self.assertEqual(len(self.worker.pushes), 2)
        self.worker.replies = []
        self.run_for(300)
        (note,) = self.alerts.sent
        fine = 'Studio Mac was fine: BloomGauge’s website couldn’t record its check-ins'
        self.assertIn(fine, note['body'])
        self.assertTrue(note['body'].endswith('. Sorry for the false notice.'))
        self.assertEqual(self.alarm.status()['problem'], None)
        self.assertGreater(len([b for b in self.beats() if b['seq'] / 1000 > start]), 5)

    def test_the_back_note_never_claims_an_alert_that_no_phone_accepted(self):
        # Staging, Sep 29: alertedAt is set when the website sent the alert, even when the
        # push service refused it (a dead Apple token answers 400).
        self.turn_on()
        for e in self.beats()[0]['envelopes']:
            self.worker.push_codes[e['endpoint']] = 400
        self.silence(1231)
        swept = gh.clock_label(self.t)  # the sweep that sent the alert
        self.alarm.tick()
        (note,) = self.alerts.sent
        self.assertNotIn('You were notified', note['body'])
        self.assertIn(
            'BloomGauge tried to notify your phone at %s, but the phone’s push service refused '
            'it (HTTP 400).' % swept,
            note['body'],
        )
        (entry,) = self.alarm.status()['incidents']
        self.assertEqual(entry['note'], note['body'])

    def test_a_gone_phone_is_marked_for_notifications_again(self):
        self.turn_on()
        gone = self.beats()[0]['envelopes'][1]['endpoint']
        self.worker.push_codes[gone] = 410
        self.silence(1231)
        self.alarm.tick()
        record = self.push.state['subscriptions'][web_digest(gone)]
        self.assertEqual(record['status'], 'expired')
        self.assertIn('Enable notifications again', record['lastError'])
        self.run_for(300)
        resealed = [b for b in self.beats() if 'envelopes' in b][-1]['envelopes']
        self.assertEqual([e['endpoint'] for e in resealed], [e for e in self.keys if e != gone][:1])
        self.assertIsNone(self.alarm.status()['problem'])  # the new set went up cleanly

    def test_only_the_push_services_own_404_or_410_expires_a_phone(self):
        """BK Main's review of Wave 2: a phone is marked expired for all of BloomGauge's pushes
        only on its push service's own 404 or 410, which the website passes on as the code of a
        'gone' problem or of a delivery (alarm-store.ts deliveryProblems, alarm-api.ts
        handleTest). A 'gone' without that code, or the website's own 404 for the whole
        request, leaves every phone alone."""
        self.turn_on()
        standing = self.beats()[0]['envelopes']
        first, second = (e['ref'] for e in standing)
        endpoint = {e['ref']: e['endpoint'] for e in standing}

        def expired():
            subscriptions = self.push.state['subscriptions']
            return [
                ref
                for ref in (first, second)
                if subscriptions[web_digest(endpoint[ref])].get('status') == 'expired'
            ]

        def check_in(problems):
            envelopes = {'count': 2, 'expiresAt': None, 'refresh': True, 'problems': problems}
            reply = {'status': 'ok', 'serverTime': self.t, 'dueAt': self.t + 1230}
            self.worker.replies = [(200, {**reply, 'envelopes': envelopes, 'incident': None}, {})]
            self.run_for(300)
            self.assertEqual(self.worker.replies, [])  # a check-in got it

        def test(reply):
            self.run_for(65)  # a test a minute at most
            self.worker.replies = [(200, reply, {})]
            self.alarm.test()
            self.alarm.tick()  # no check-in is due: the test gets the reply
            self.assertEqual(self.worker.replies, [])

        check_in([{'ref': first, 'status': 'gone'}, {'ref': second, 'status': 'gone', 'code': 500}])
        check_in([{'ref': first, 'status': 'gone', 'code': '410'}])
        self.worker.replies = [(404, {'message': 'Unknown device'}, {})]  # the website's own
        self.run_for(300)
        gone = {'ref': first, 'status': 'gone'}
        test({'deliveries': [{'ref': first, 'code': 201, 'reason': None}], 'problems': [gone]})
        test({'deliveries': [{'ref': first, 'code': None, 'reason': None}], 'problems': []})
        self.assertEqual(expired(), [])
        self.assertNotEqual((self.alarm.status()['problem'] or {}).get('code'), 'gone')
        check_in([{'ref': second, 'status': 'gone', 'code': 410}])  # the push service's own
        self.assertEqual(expired(), [second])
        self.assertEqual(self.alarm.status()['problem']['code'], 'gone')
        test({'deliveries': [{'ref': first, 'code': 404, 'reason': None}], 'problems': []})
        self.assertEqual(expired(), [first, second])

    def test_a_held_alert_is_shown_in_the_app_only(self):
        self.turn_on()
        self.worker.rows[self.alarm.saved['id']]['last_alert'] = self.t
        self.silence(1231)
        self.assertEqual(self.worker.pushes, [])
        self.alarm.tick()
        self.assertEqual(self.alerts.sent, [])
        (entry,) = self.alarm.status()['incidents']
        self.assertTrue(entry['note'].startswith('Offline '))
        self.assertTrue(entry['note'].endswith('; no notification (at most one an hour).'))
        self.run_for(300)
        self.run_for(300)
        self.assertIsNone(self.worker.rows[self.alarm.saved['id']]['incident'])

    def test_a_notice_held_for_quiet_hours_is_named_so(self):
        """By default notices wait for the owner's quiet hours (duringQuiet False): the website
        holds one until they end, and none goes out if the Mac is back by then."""
        start = time.localtime(self.t - 3600)
        end = time.localtime(self.t + 3 * 3600)
        self.ctx['quietHours'] = {
            'enabled': True,
            'start': '%02d:%02d' % (start.tm_hour, start.tm_min),
            'end': '%02d:%02d' % (end.tm_hour, end.tm_min),
        }
        self.turn_on()
        quiet = self.beats()[0]['settings']['quiet']
        self.assertEqual(quiet['end'], end.tm_hour * 60 + end.tm_min)
        silent = self.t
        self.t += 1800
        until = time.mktime(end[:5] + (0, 0, 0, -1))
        incident = {
            'id': 'a1b2c3d4e5f60718',
            'state': 'resolved',
            'silentSince': silent,
            'heldUntil': until,
            'alertedAt': None,
            'resolvedAt': self.t,
            'deliveries': [],
        }
        reply = {'status': 'ok', 'serverTime': self.t, 'dueAt': self.t + 1230}
        self.worker.replies = [(200, {**reply, 'envelopes': {}, 'incident': incident}, {})]
        self.alarm.tick()
        (entry,) = self.alarm.status()['incidents']
        self.assertEqual(
            entry['note'],
            'Offline %s–%s; no notification (quiet hours).'
            % (gh.clock_label(silent), gh.clock_label(self.t)),
        )
        self.assertEqual(self.alerts.sent, [])
        # "Also during quiet hours": the quiet hours aren't sent.
        self.alarm.update_settings({'duringQuiet': True})
        self.alarm.tick()
        self.assertIsNone(self.beats()[-1]['settings']['quiet'])

    def test_a_back_note_that_cannot_go_yet_is_retried(self):
        self.turn_on()
        self.silence(1231)
        self.alerts.result = 'retry'
        self.alarm.tick()
        self.assertEqual(len(self.alerts.sent), 1)
        self.alerts.result = 'sent'
        self.run_for(5)
        self.assertEqual(len(self.alerts.sent), 2)
        self.run_for(60)
        self.assertEqual(len(self.alerts.sent), 2)
        self.assertEqual(len({s['id'] for s in self.alerts.sent}), 1)

    def test_the_back_note_waits_for_quiet_hours_and_goes_out_when_they_end(self):
        """Wave 1 (Andrew, Sep 29): a recovery that worked is good news, so quiet hours hold the
        "back" note (urgent=False) like the manager's; it goes out when they end, hours later,
        still saying when the Mac came back. Held longer than BACK_HELD, it is dropped; a note
        that fails for another reason is dropped after BACK_FRESH, as before."""
        self.turn_on()
        self.silence(1231)
        self.alerts.result = 'quiet'
        self.alarm.tick()
        (note,) = self.alerts.sent
        self.assertIs(note['urgent'], False)
        back = gh.clock_label(self.t)
        self.assertIn('Back at %s' % back, note['body'])
        self.t += 6 * 3600  # still inside quiet hours: held again
        self.alarm.tick()
        self.assertEqual(len(self.alerts.sent), 2)
        self.alerts.result = 'sent'
        self.t += 3600  # quiet hours are over
        self.alarm.tick()
        self.assertEqual(len(self.alerts.sent), 3)
        self.assertIn('Back at %s' % back, self.alerts.sent[-1]['body'])
        self.run_for(60)
        self.assertEqual(len(self.alerts.sent), 3)  # once
        self.assertEqual(self.alarm.saved['backPending'], [])

    def test_a_held_back_note_is_dropped_after_twelve_hours(self):
        self.turn_on()
        self.silence(1231)
        self.alerts.result = 'quiet'
        self.alarm.tick()
        self.assertEqual(len(self.alerts.sent), 1)
        self.alerts.result = 'sent'
        self.t += gh.BACK_HELD + 60
        self.alarm.tick()
        self.assertEqual(len(self.alerts.sent), 1)
        self.assertEqual(self.alarm.saved['backPending'], [])
        # One that couldn't go for another reason (no phone ready) keeps the 30-minute limit.
        self.silence(1231)
        self.alerts.result = 'retry'
        self.alarm.tick()
        sent = len(self.alerts.sent)
        self.assertEqual(sent, 2)
        self.alerts.result = 'sent'
        self.t += gh.BACK_FRESH + 60
        self.alarm.tick()
        self.assertEqual(len(self.alerts.sent), sent)


class SleepTests(AlarmCase):
    """Review A1: a check-in says "this Mac is up", so none goes out while it sleeps. macOS
    runs the collector in maintenance DarkWakes (about 45 s, with network) and posts no
    did-wake or will-sleep for them; only the shell's did-wake (a full wake), or 10 minutes of
    running without a gap, ends the hold."""

    phones = 2

    def notices(self):
        """The incidents the website sent a notice for (one push per phone each)."""
        return sorted({p[3] for p in self.worker.pushes})

    def lid_night(self, every):
        """Andrew's Sep 26 night (pmset log, test_guardian_verdict.py): Clamshell Sleep at
        20:49, a maintenance DarkWake at 21:05:03 and then every `every` seconds, each about
        45 s with the loop ticking in it, and the full wake at 00:29."""
        self.turn_on()
        self.run_for(600)
        self.root = {'sleepReason': 'Clamshell Sleep', 'lidClosed': True, 'lidSleeps': True}
        slept = self.t  # 20:49
        self.alarm.lifecycle('will-sleep')
        beat = self.beats()[-1]
        self.assertEqual((beat['state'], beat['expectWithinSec']), ('sleeping-soon', 0))
        self.assertIn('contextEnvelopes', beat)
        checked_in = len(self.beats())
        full_wake = slept + 3 * 3600 + 40 * 60  # 00:29
        self.sleep(16 * 60 + 3, reason='Clamshell Sleep')  # 21:05:03
        dark_wakes = 0
        while True:
            self.ctx['verdict'] = 'asleep'
            self.dark_wake(45)
            dark_wakes += 1
            message = 'checked in during DarkWake %d' % dark_wakes
            self.assertEqual(len(self.beats()), checked_in, message)
            self.assertEqual(self.alerts.sent, [])
            if self.t + every - 45 >= full_wake:
                break
            self.sleep(every - 45)
        self.sleep(full_wake - self.t)
        self.assertEqual(len(self.notices()), 1)  # the lid notice, once
        opened = self.opened(self.worker.pushes[0])
        self.assertIn('when its lid closed', opened['body'])
        self.assertEqual(self.alerts.sent, [])  # no "back" note while the lid is shut
        # 00:29: the lid opens; macOS posts did-wake.
        self.ctx['verdict'] = 'earning'
        self.root = {'sleepReason': 'Maintenance Sleep', 'lidClosed': False, 'lidSleeps': True}
        self.alarm.lifecycle('did-wake')
        self.alarm.tick()
        self.assertEqual(len(self.beats()), checked_in + 1)
        (note,) = self.alerts.sent
        self.assertTrue(
            note['body'].startswith(
                'Back at %s after 3 h 40 min offline (the lid was closed). You were notified at '
                % gh.clock_label(full_wake)
            ),
            note['body'],
        )
        self.run_for(3600)
        self.worker.sweep()
        self.assertEqual(len(self.notices()), 1)
        self.assertEqual(len(self.alerts.sent), 1)
        return dark_wakes

    def test_a_lid_closed_night_with_dark_wakes_every_15_minutes(self):
        self.assertEqual(self.lid_night(15 * 60), 14)

    def test_a_lid_closed_night_with_dark_wakes_every_hour(self):
        self.assertEqual(self.lid_night(3600), 4)

    def test_an_apple_menu_sleep_with_a_dark_wake_sends_no_notice(self):
        """Review A's repro: a Software Sleep, a DarkWake 50 minutes later in which the loop
        ticks and G3 says "asleep", then 20 more minutes: no notice."""
        self.turn_on()
        self.root = {'sleepReason': 'Software Sleep', 'lidClosed': False}
        self.alarm.lifecycle('will-sleep')
        self.assertIsNone(self.beats()[-1]['expectWithinSec'])
        self.sleep(3000, reason='Software Sleep')
        self.t += 5
        self.ctx['verdict'] = 'asleep'
        self.alarm.tick()
        self.sleep(1240)
        self.assertEqual(self.worker.pushes, [])
        self.assertEqual(len(self.beats()), 2)

    def test_without_a_sleep_notice_kern_sleeptime_tells_a_sleep_from_a_stall(self):
        """The shell's will-sleep didn't arrive (or no shell, a run from source): the Mac
        slept all the same, so its DarkWakes don't check in either; a notice goes out (it
        didn't say the sleep was on purpose) and the "back" note waits for the full wake."""
        self.turn_on()
        self.run_for(60)
        self.sleep(1800, reason='Idle Sleep')
        self.assertEqual(len(self.notices()), 1)
        for _ in range(3):
            self.dark_wake(45)
            self.sleep(900 - 45)
        self.assertEqual(len(self.beats()), 1)
        self.assertEqual(self.alerts.sent, [])
        self.alarm.lifecycle('did-wake')
        self.alarm.tick()
        self.assertEqual(len(self.beats()), 2)
        self.assertEqual(len(self.alerts.sent), 1)

    def test_ten_minutes_awake_without_a_wake_notice_resume_check_ins(self):
        """No did-wake at all: after 10 minutes of running without a gap the Mac is taken to
        be awake, unless its lid is closed and closing it sleeps the Mac."""
        self.turn_on()
        self.run_for(60)
        self.sleep(1800, reason='Idle Sleep')
        self.root = {'sleepReason': 'Idle Sleep', 'lidClosed': True, 'lidSleeps': True}
        self.run_for(700)
        self.assertEqual(len(self.beats()), 1)  # a lid-closed DarkWake that runs long
        self.root = {'sleepReason': 'Idle Sleep', 'lidClosed': False, 'lidSleeps': True}
        self.run_for(495)
        self.assertEqual(len(self.beats()), 1)
        self.run_for(10)
        self.assertEqual(len(self.beats()), 2)
        # With a display keeping a closed Mac awake, the closed lid doesn't hold it.
        self.sleep(600, reason='Idle Sleep')
        self.root = {'sleepReason': 'Idle Sleep', 'lidClosed': True, 'lidSleeps': False}
        self.run_for(605)
        self.assertEqual(len(self.beats()), 3)

    def test_the_sleep_reason_read_at_will_sleep_is_logged(self):
        """Review A N9: for the soak (is the reason already this sleep's at will-sleep?)."""
        self.turn_on()
        self.root = {'sleepReason': 'Maintenance Sleep', 'lidClosed': True, 'lidSleeps': True}
        with self.assertLogs('bloom.guardian.alarm', 'INFO') as logs:
            self.alarm.lifecycle('will-sleep')
        self.assertIn(
            'Outside alarm: going to sleep (macOS reason Maintenance Sleep, lid closed): lid',
            logs.output[-1],
        )
        beat = self.beats()[-1]
        self.assertEqual((beat['expectWithinSec'], 'contextEnvelopes' in beat), (0, True))

    def test_a_cancelled_sleep_resumes_and_a_wake_notice_first_is_no_sleep(self):
        """A will-sleep with no gap within 90 s was cancelled: back to the schedule. A did-wake
        handled before the loop's first pass after a sleep ends the hold at once."""
        self.turn_on()
        self.alarm.lifecycle('will-sleep')
        self.run_for(95)
        self.assertEqual(self.beats()[-1]['state'], 'earning')
        self.alarm.lifecycle('will-sleep')
        self.sleep(3000, reason='Idle Sleep')
        self.alarm.lifecycle('did-wake')  # before the loop's first pass
        self.alarm.tick()
        self.assertEqual(self.beats()[-1]['state'], 'earning')
        self.assertIsNone(self.alarm.run['asleep'])

    def test_a_wake_notice_during_the_loops_sleep_check_ends_the_hold(self):
        """did-wake arrives while the loop is reading kern.sleeptime for its gap."""
        self.turn_on()
        self.run_for(60)
        read = self.alarm.system['sleep']

        def during():
            self.alarm.lifecycle('did-wake')
            return read()

        self.alarm.system['sleep'] = during
        self.sleep(3000, reason='Idle Sleep')
        self.alarm.tick()
        self.assertIsNone(self.alarm.run['asleep'])
        self.assertEqual(len(self.beats()), 2)

    def test_while_asleep_only_deletions_run(self):
        """A DarkWake retries a pending DELETE (turning off can't wait), but sends no test,
        "back" note or check-in."""
        self.turn_on()
        old = self.alarm.saved['id']
        self.worker.replies = [(None, None, {})]
        self.alarm.disable()
        self.alarm.tick()  # the DELETE fails: tried again in a minute
        self.alarm.enable(True)
        self.alarm.tick()
        self.alarm.test()
        self.alarm.lifecycle('will-sleep')
        checked_in = len(self.beats())
        self.sleep(1800)
        self.dark_wake(45)
        self.assertEqual(self.calls('test'), [])
        self.assertEqual(len(self.beats()), checked_in)
        self.assertEqual(len(self.calls('delete')), 2)
        self.assertNotIn(old, self.worker.rows)
        self.assertEqual(self.alarm.saved['deletions'], [])


class DeliberateQuietTests(AlarmCase):
    """Review A2: a pause, or Darkbloom's availability schedule, isn't forgotten when the Mac
    then sleeps, powers off or quits."""

    def paused(self, **ctx):
        self.turn_on()
        self.ctx.update(scope='stopped', **ctx)
        self.run_for(65)
        self.assertEqual(self.beats()[-1]['state'], 'paused')

    def test_paused_then_idle_sleep_sends_no_notice(self):
        self.paused()
        self.alarm.lifecycle('will-sleep')  # pausing lets the Mac idle-sleep
        beat = self.beats()[-1]
        self.assertEqual((beat['state'], beat['expectWithinSec']), ('sleeping-soon', None))
        self.assertNotIn('contextEnvelopes', beat)
        self.sleep(86400)
        self.assertEqual(self.worker.pushes, [])

    def test_paused_then_the_lid_closes_sends_no_notice(self):
        self.paused()
        self.root = {'sleepReason': 'Clamshell Sleep', 'lidClosed': True, 'lidSleeps': True}
        self.alarm.lifecycle('will-sleep')
        self.assertIsNone(self.beats()[-1]['expectWithinSec'])
        self.sleep(86400)
        self.assertEqual(self.worker.pushes, [])

    def test_the_schedule_window_outlasts_a_lid_sleep(self):
        self.paused(scheduleUntil=self.t + 65 + 8 * 3600)
        self.root = {'sleepReason': 'Clamshell Sleep', 'lidClosed': True, 'lidSleeps': True}
        self.alarm.lifecycle('will-sleep')
        beat = self.beats()[-1]
        self.assertEqual(beat['expectWithinSec'], 8 * 3600)
        self.assertNotIn('contextEnvelopes', beat)
        self.sleep(8 * 3600 + 900 - 300)
        self.assertEqual(self.worker.pushes, [])  # not at 15 minutes
        self.sleep(600)
        self.assertEqual(len(self.worker.pushes), 1)  # not back when the window opened
        self.assertIn('stopped checking in', self.opened(self.worker.pushes[0])['body'])

    def restart_while_paused(self, reason, state):
        self.paused()
        self.alarm.lifecycle('will-power-off')
        self.assertIsNone(self.beats()[-1]['expectWithinSec'])
        self.alarm.lifecycle('will-quit', reason)
        beat = self.beats()[-1]
        self.assertEqual((beat['state'], beat['expectWithinSec']), (state, None))
        self.assertNotIn('contextEnvelopes', beat)
        self.alarm.final()
        self.sleep(86400)
        self.assertEqual(self.worker.pushes, [])

    def test_paused_then_a_restart_sends_no_notice(self):
        self.restart_while_paused('restart', 'shutting-down')

    def test_paused_then_an_update_sends_no_notice(self):
        self.restart_while_paused('update', 'paused')  # 'updating' can't be open-ended


def web_digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


class OptOutTests(AlarmCase):
    def test_turning_off_deletes_the_websites_copy_then_the_credentials(self):
        self.turn_on()
        alarm_id, secret = self.alarm.saved['id'], self.alarm.saved['secret']
        view = self.alarm.disable()
        self.assertEqual(view['phase'], 'turning-off')
        self.assertTrue(view['deletion']['pending'])
        self.alarm.tick()
        (delete,) = self.calls('delete')
        self.assertEqual(delete[0], 'DELETE')
        self.assertEqual(delete[2], {'schema': 1, 'id': alarm_id})
        self.assertNotIn(alarm_id, self.worker.rows)
        saved = json.loads((self.folder / gh.STATE_FILENAME).read_text())
        self.assertNotIn(secret, json.dumps(saved))
        self.assertNotIn(alarm_id, json.dumps(saved))
        view = self.alarm.status()
        self.assertEqual(view['phase'], 'off')
        self.assertEqual(view['deletion']['deletedAt'], self.t)
        n = len(self.worker.log)
        self.run_for(3600)
        self.assertEqual(len(self.worker.log), n)  # nothing more is sent
        # The website's receipt: that ID and secret can't come back.
        again = {'schema': 1, 'id': alarm_id, 'appVersion': '1.36.64'}
        status, _, _ = self.worker.transport(
            'POST',
            BASE + '/register',
            json.dumps(again).encode(),
            {'Content-Type': 'application/json', 'Authorization': 'Bearer ' + secret},
            8,
        )
        self.assertEqual(status, 403)
        view = self.alarm.enable(True)
        self.assertNotEqual(self.alarm.saved['id'], alarm_id)  # always a new ID

    def test_deletion_retries_follow_their_delays_and_survive_a_restart(self):
        """Review A N6: the website's row stays armed until the DELETE lands, so it is retried
        every minute for the first 30 minutes (a notice is due about 20 minutes after the last
        check-in), then after 30 min, 6 h and 24 h, then waits for Retry now."""
        self.turn_on()
        self.alarm.disable()
        self.worker.replies = [(None, None, {})] * 40
        times = []
        for _ in range(len(gh.DELETE_DELAYS) + 1):
            n = len(self.calls('delete'))
            self.t = max(self.t, self.alarm.saved['deletions'][0]['nextAttemptAt'])
            self.alarm.tick()
            self.assertEqual(len(self.calls('delete')), n + 1)
            times.append(self.t)
            if len(times) == 3:
                self.alarm = self.make()  # the app restarted meanwhile
        gaps = [round(b - a) for a, b in zip(times, times[1:])]
        self.assertEqual(gaps, [60] * 30 + [1800, 21600, 86400])
        self.assertLessEqual(times[30] - times[0], 1800)  # every minute for the first 30
        view = self.alarm.status()
        self.assertTrue(view['deletion']['paused'])
        n = len(self.calls('delete'))
        self.t += 7 * 86400
        self.alarm.tick()
        self.assertEqual(len(self.calls('delete')), n)  # waits for Retry now
        self.worker.replies = []
        self.alarm.retry_delete()
        self.alarm.tick()
        self.assertEqual(self.alarm.status()['phase'], 'off')

    def test_a_firewall_page_does_not_count_as_deleted(self):
        """Review A B2: only the website's own 403/404 (its JSON error) forgets the
        credentials; an HTML page from a firewall deletes nothing, so it is tried again."""
        self.turn_on()
        alarm_id = self.alarm.saved['id']
        self.alarm.disable()
        self.worker.replies = [(403, None, {})]
        self.alarm.tick()
        self.assertEqual([d['id'] for d in self.alarm.saved['deletions']], [alarm_id])
        self.assertIn(alarm_id, self.worker.rows)
        self.t += 60
        self.alarm.tick()
        self.assertEqual(self.alarm.saved['deletions'], [])
        self.assertNotIn(alarm_id, self.worker.rows)

    def test_enabling_again_while_an_old_deletion_waits(self):
        self.turn_on()
        self.alarm.disable()
        self.worker.replies = [(None, None, {})]
        self.alarm.tick()
        self.alarm.enable(True)
        self.alarm.tick()
        self.assertTrue(self.alarm.status()['deletion']['pending'])
        self.assertEqual(self.alarm.status()['phase'], 'on')
        self.run_for(60)
        self.assertFalse(self.alarm.status()['deletion']['pending'])
        self.assertEqual(len(self.worker.rows), 1)


class TransportTests(AlarmCase):
    def test_real_http_against_a_local_mock_of_the_website(self):
        server = self.worker.serve()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        base = 'http://127.0.0.1:%d/api/alarm/v1' % server.server_port
        self.alarm = self.make(transport=None, base=base)
        self.turn_on()
        self.assertEqual([entry[1] for entry in self.worker.log], ['register', 'beat'])
        self.assertTrue(self.alarm.status()['armed'])
        self.alarm.disable()
        self.alarm.tick()
        self.assertEqual(self.worker.rows, {})

    def test_the_transport_goes_only_to_the_website(self):
        with self.assertRaises(ValueError) as refused:
            gh.make_transport('https://example.com/api/alarm/v1')
        self.assertEqual(
            str(refused.exception), 'Offline notices check in only with bloomformac.com.'
        )
        with self.assertRaises(ValueError):
            gh.make_transport('http://bloomformac.com/api/alarm/v1')
        transport = gh.make_transport()
        for method, url in (
            ('GET', gh.ENDPOINT + '/beat'),
            ('POST', 'https://bloomformac.com/api/usage/v1'),
            ('POST', gh.ENDPOINT + '/beat?x=1'),
            ('DELETE', gh.ENDPOINT + '/beat'),
        ):
            with self.assertRaises(ValueError):
                transport(method, url, b'{}', {}, 1)

    def test_tls_uses_certifi_roots_like_web_push(self):
        """Review A N12: an explicit certificate-verified context with certifi's roots, not
        whatever SSL_CERT_FILE the runtime happens to set. No request leaves the process."""
        openers = []

        class Opener:
            def open(self, request, timeout=None):
                raise urllib.error.URLError('stopped before the network')

        def build(*handlers):
            openers.append(handlers)
            return Opener()

        transport = gh.make_transport()
        with mock.patch.object(gh.urllib.request, 'build_opener', build):
            with self.assertRaises(urllib.error.URLError):
                transport('POST', gh.ENDPOINT + '/beat', b'{}', {}, 1)
            with self.assertRaises(urllib.error.URLError):
                transport('POST', gh.ENDPOINT + '/beat', b'{}', {}, 1)
        (first, second) = openers
        https = [h for h in first if isinstance(h, urllib.request.HTTPSHandler)]
        self.assertEqual(len(https), 1)
        context = https[0]._context
        self.assertEqual(context.verify_mode, gh.ssl.CERT_REQUIRED)
        self.assertTrue(context.check_hostname)
        self.assertGreater(context.cert_store_stats()['x509_ca'], 100)  # certifi's bundle
        (again,) = [h for h in second if isinstance(h, urllib.request.HTTPSHandler)]
        self.assertIs(again._context, context)  # made once
        self.assertTrue(any(isinstance(h, gh._NoRedirect) for h in first))
        proxies = [h for h in first if isinstance(h, urllib.request.ProxyHandler)]
        self.assertEqual([p.proxies for p in proxies], [{}])


class RouteTests(unittest.TestCase):
    """The collector's routes, with the Handler and a Collector (no network: the alarm's
    transport is replaced before anything can send)."""

    def setUp(self):
        from collector import Collector, Handler
        from http.server import ThreadingHTTPServer

        self.tmp = tempfile.TemporaryDirectory()
        root = pathlib.Path(self.tmp.name)
        (root / 'index.html').write_text('dashboard')
        self.token = 'n' * 64
        Handler.collector = self.c = Collector(root, native_token=self.token)
        Handler.static_root = root
        Handler.session_token, Handler.dev, Handler.setup_preview = '', False, False
        self.sent = []
        self.c.outside_alarm.transport = lambda *a: self.sent.append(a) or (None, None, {})
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.base = 'http://127.0.0.1:%d' % self.server.server_port

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.c.close()
        self.tmp.cleanup()

    def post(self, path, body, **headers):
        request = urllib.request.Request(
            self.base + path,
            data=json.dumps(body).encode(),
            headers={'Content-Type': 'application/json', **headers},
            method='POST',
        )
        try:
            with urllib.request.urlopen(request, timeout=5) as response:
                return response.status, json.loads(response.read() or b'null')
        except urllib.error.HTTPError as error:
            payload = error.read()
            try:
                return error.code, json.loads(payload)
            except ValueError:
                return error.code, None

    def test_status_and_actions(self):
        with urllib.request.urlopen(self.base + '/api/guardian/alarm', timeout=5) as response:
            view = json.load(response)
        self.assertEqual((view['available'], view['enabled'], view['phase']), (True, False, 'off'))
        self.assertFalse(view['phoneReady'])  # no phone: the card stays hidden (v1)
        status, _ = self.post('/api/guardian/alarm', {'action': 'enable', 'consent': True})
        self.assertEqual(status, 403)  # no action header
        status, reply = self.post(
            '/api/guardian/alarm',
            {'action': 'enable', 'consent': True},
            **{'X-Bloom-Action': 'guardian-alarm'},
        )
        self.assertEqual(status, 400)
        self.assertEqual(reply['error'], gh.NEEDS_PHONE)
        status, reply = self.post(
            '/api/guardian/alarm', {'action': 'launch'}, **{'X-Bloom-Action': 'guardian-alarm'}
        )
        self.assertEqual((status, reply['error']), (400, 'Unknown request.'))
        self.assertEqual(self.sent, [])

    def test_the_status_has_the_offline_notices_phone_switch(self):
        with urllib.request.urlopen(self.base + '/api/guardian/alarm', timeout=5) as response:
            view = json.load(response)
        self.assertIs(view['phoneSwitch'], True)  # the Offline notices kind, on by default
        self.c.notify_settings.save({'kinds': {'offline': {'phone': False}}})
        with urllib.request.urlopen(self.base + '/api/guardian/alarm', timeout=5) as response:
            view = json.load(response)
        self.assertIs(view['phoneSwitch'], False)

    def test_without_the_module_the_lifecycle_notice_is_answered_quietly(self):
        """Review A N8: in a build without guardian_heartbeat the Swift app's sleep and wake
        notices get a 404 and log no "refused a change" warning."""
        import collector

        records = []

        class Keep(logging.Handler):
            def emit(self, record):
                records.append(record)

        keep = Keep(level=logging.WARNING)
        logging.getLogger('bloom.collector').addHandler(keep)
        self.addCleanup(logging.getLogger('bloom.collector').removeHandler, keep)
        good = {'X-Bloom-Native': self.token, 'X-Bloom-Action': 'lifecycle'}
        with mock.patch.object(collector, 'guardian_heartbeat', None):
            status, _ = self.post('/api/lifecycle/native', {'event': 'will-sleep'}, **good)
        self.assertEqual(status, 404)
        self.assertEqual([r.getMessage() for r in records], [])

    def test_a_broken_module_leaves_the_collector_running_without_offline_notices(self):
        """Review A N7: like guardian_power, a guardian_heartbeat that fails to import (not
        just a missing one) turns offline notices off instead of stopping the collector."""
        with tempfile.TemporaryDirectory() as temp:
            (pathlib.Path(temp) / 'guardian_heartbeat.py').write_text(
                "raise RuntimeError('broken on purpose')\n"
            )
            code = (
                'import sys; sys.path.insert(0, %r)\n'
                'import bloom_log, collector, notify_settings\n'
                'assert collector.guardian_heartbeat is None\n'
                "assert 'offline' not in notify_settings.KINDS\n"
                'bloom_log.setup()  # as the app does after its imports: the error is written\n'
                "print('ok')\n" % temp
            )
            result = subprocess.run(
                [sys.executable, '-c', code],
                cwd=str(NATIVE),
                capture_output=True,
                text=True,
                timeout=120,
                env={**os.environ, 'PYTHONDONTWRITEBYTECODE': '1'},
            )
        self.assertEqual(result.stdout.strip().splitlines()[-1:], ['ok'], result.stderr[-2000:])
        self.assertIn('Offline notices are off: guardian_heartbeat could not load', result.stderr)

    def test_changes_need_the_window_cookie_but_lifecycle_uses_the_native_token(self):
        from collector import Handler

        Handler.session_token = 'a' * 36 + '-' + 'b' * 36
        self.addCleanup(setattr, Handler, 'session_token', '')
        action = {'X-Bloom-Action': 'guardian-alarm'}
        status, reply = self.post('/api/guardian/alarm', {'action': 'disable'}, **action)
        self.assertEqual((status, reply['status']), (403, 'session'))
        cookie = {'Cookie': 'bloom_session=' + Handler.session_token}
        status, _ = self.post('/api/guardian/alarm', {'action': 'disable'}, **action, **cookie)
        self.assertEqual(status, 200)
        good = {'X-Bloom-Native': self.token, 'X-Bloom-Action': 'lifecycle'}
        reply = self.post('/api/lifecycle/native', {'event': 'did-wake'}, **good)
        self.assertEqual(reply, (200, {'ok': True}))
        with urllib.request.urlopen(self.base + '/api/guardian/alarm', timeout=5) as response:
            self.assertEqual(response.status, 200)  # reads stay open, like the other cards

    def test_lifecycle_route_needs_the_native_token(self):
        body = {'event': 'will-sleep'}
        self.assertEqual(self.post('/api/lifecycle/native', body)[0], 403)
        wrong = {'X-Bloom-Native': 'x' * 64, 'X-Bloom-Action': 'lifecycle'}
        self.assertEqual(self.post('/api/lifecycle/native', body, **wrong)[0], 403)
        good = {'X-Bloom-Native': self.token, 'X-Bloom-Action': 'lifecycle'}
        self.assertEqual(self.post('/api/lifecycle/native', {'event': 'nap'}, **good)[0], 400)
        reasoned = {'event': 'will-sleep', 'reason': 'user'}
        self.assertEqual(self.post('/api/lifecycle/native', reasoned, **good)[0], 400)
        self.assertEqual(
            self.post('/api/lifecycle/native', {'event': 'will-quit', 'reason': 'user'}, **good),
            (200, {'ok': True}),
        )
        self.assertEqual(self.post('/api/lifecycle/native', body, **good), (200, {'ok': True}))
        self.assertEqual(self.sent, [])  # off: nothing leaves the Mac

    def test_the_phone_listener_never_reaches_the_lifecycle_route(self):
        from guardian_heartbeat import _lifecycle_route

        class Headers(dict):
            def get_all(self, key, default=None):
                return [self[key]] if key in self else default

        replies = []
        handler = SimpleNamespace(
            collector=self.c,
            remote_view=True,
            headers=Headers({'X-Bloom-Native': self.token, 'X-Bloom-Action': 'lifecycle'}),
            permitted=lambda: True,
            small_json=lambda limit: {'event': 'will-sleep'},
            respond_json=lambda data, status=200: replies.append((status, data)),
            send_error=lambda status: replies.append((status, None)),
        )
        _lifecycle_route(handler)
        self.assertEqual(replies, [(403, None)])
        handler.remote_view = False
        _lifecycle_route(handler)
        self.assertEqual(replies[-1], (200, {'ok': True}))

    def test_the_phone_may_turn_it_off_but_never_on(self):
        from guardian_heartbeat import _alarm_route

        class Headers(dict):
            def get_all(self, key, default=None):
                return [self[key]] if key in self else default

        replies = []
        handler = SimpleNamespace(
            collector=self.c,
            remote_view=True,
            setup_preview=False,
            path='/api/guardian/alarm',
            headers=Headers(
                {
                    'X-Bloom-Action': 'guardian-alarm',
                    'Origin': 'https://mac.tail.ts.net:8443',
                    'Host': 'mac.tail.ts.net:8443',
                }
            ),
            session_ok=lambda: True,
            permitted=lambda: True,
            respond_json=lambda data, status=200: replies.append((status, data)),
            send_error=lambda status: replies.append((status, None)),
        )
        for action, expected in (
            ({'action': 'enable', 'consent': True}, 403),
            ({'action': 'settings', 'settings': {'graceSec': 600}}, 403),
            ({'action': 'disable'}, 200),
        ):
            handler.small_json = lambda limit, action=action: dict(action)
            replies.clear()
            _alarm_route(handler)
            self.assertEqual(replies[-1][0], expected, action)
            if action['action'] == 'enable':
                self.assertEqual(
                    replies[-1][1], {'error': 'Turn on offline notices from BloomGauge on the Mac.'}
                )
        handler.headers['Origin'] = 'https://evil.example'
        replies.clear()
        _alarm_route(handler)
        self.assertEqual(replies[-1], (403, None))


class OfflineKindTests(unittest.TestCase):
    """notify_settings' 'offline' kind (OFFLINE-NOTICE-SPEC 5): "Offline notices" in the
    Notifications list, only where this build has offline notices."""

    def setUp(self):
        from history import History

        self.h = History(':memory:')
        self.addCleanup(self.h.close)

    def test_the_kind_exists_where_offline_notices_do(self):
        import notify_settings as ns

        self.assertIs(ns.OFFLINE, gh.available())
        self.assertTrue(ns.OFFLINE)  # a run from source has them
        self.assertEqual(ns.KINDS[-1], 'offline')
        self.assertEqual(ns.DEFAULTS['kinds']['offline'], {'mac': True, 'phone': True})
        self.assertNotIn('offline', ns.URGENT)  # quiet hours hold it like other notices
        fresh = ns.NotificationSettings(self.h).get()['kinds']['offline']
        self.assertEqual(fresh, {'mac': True, 'phone': True})
        self.assertIsNone(self.h.cache('notification-settings'))  # nothing saved for a default

    def test_settings_saved_before_it_existed_start_as_the_problems_switches(self):
        """Like power alerts: an owner with everything off stays "All off"."""
        import notify_settings as ns

        old = {k: dict(v) for k, v in ns.DEFAULTS['kinds'].items() if k != 'offline'}
        old['problems'] = {'mac': False, 'phone': False}
        self.h.cache('notification-settings', {'kinds': old})
        settings = ns.NotificationSettings(self.h)
        self.assertEqual(settings.get()['kinds']['offline'], {'mac': False, 'phone': False})
        stored = self.h.cache('notification-settings')['kinds']['offline']
        self.assertEqual(stored, {'mac': False, 'phone': False})  # saved once
        settings.save({'kinds': {'problems': {'mac': True, 'phone': True}}})
        self.assertEqual(settings.get()['kinds']['offline'], {'mac': False, 'phone': False})
        self.h.cache('notification-settings', {'kinds': {'problems': {'phone': False}}})
        self.assertEqual(settings.get()['kinds']['offline'], {'mac': True, 'phone': False})
        self.assertEqual(settings.get()['kinds']['power'], {'mac': True, 'phone': False})

    def without(self, code):
        return subprocess.run(
            [sys.executable, '-c', code],
            cwd=str(NATIVE),
            capture_output=True,
            text=True,
            timeout=120,
            env={**os.environ, 'PYTHONDONTWRITEBYTECODE': '1'},
        )

    def test_a_public_tree_or_an_unreleased_build_has_no_offline_kind(self):
        public = self.without(
            "import sys; sys.modules['guardian_heartbeat'] = None\n"
            'import notify_settings as ns\n'
            "assert not ns.OFFLINE and 'offline' not in ns.KINDS\n"
            "assert 'offline' not in ns.DEFAULTS['kinds']\n"
            "print('ok')\n"
        )
        self.assertEqual(public.stdout.strip(), 'ok', public.stderr[-2000:])
        for released, expected in ((False, 'False'), (True, 'True')):
            with self.subTest(released=released):
                beta = self.without(
                    'import guardian_heartbeat as gh\n'
                    'gh.override_allowed = lambda resources=None: False  # a beta bundle\n'
                    'gh.RELEASE_ENABLED = %r\n'
                    'import notify_settings as ns\n'
                    "print(ns.OFFLINE, 'offline' in ns.KINDS)\n" % released
                )
                self.assertEqual(beta.stdout.split(), [expected, expected], beta.stderr[-2000:])


class BackNoteSwitchTests(AlarmCase):
    def test_the_back_note_follows_the_offline_notices_switches(self):
        """The Mac switch only decides the Mac copy of the "back" note; the phone copy goes
        the ordinary way (web_push), like other notices."""
        from alerts import Alerts
        from history import History
        from notify_settings import NotificationSettings

        h = History(':memory:')
        self.addCleanup(h.close)
        settings = NotificationSettings(h)
        settings.save({'kinds': {'offline': {'mac': False, 'phone': True}}})
        push = mock.Mock()
        push.enqueue_notice.return_value = True
        push.has_event.return_value = False
        push.ready.return_value = True
        alerts = Alerts(h, settings, push, clock=lambda: self.t)
        self.alarm = self.make(alerts=alerts)
        self.turn_on()
        self.t += 1231
        self.worker.sweep()
        self.alarm.tick()
        self.assertEqual(len(self.worker.pushes), 1)
        push.enqueue_notice.assert_called_once()
        self.assertTrue(push.enqueue_notice.call_args.args[2].endswith(' is back'))
        self.assertEqual(alerts.poll(ACCOUNT, 'granted', self.t)['items'], [])  # no Mac copy
        (recent,) = alerts.recent(ACCOUNT)
        self.assertEqual((recent['kind'], recent['channels']), ('offline', ['phone']))



class QuietHoursOffTests(AlarmCase):
    """Andrew, Sep 30 ~16:20: "serve the notifications as soon as we can, really for anything."
    Quiet hours are off by default (notify_settings, since alerts began) and only the owner's
    switch turns them on. Pinned here, wired as the collector does it with the real notification
    settings and alerts: off, the check-in says nothing about quiet hours (settings.quiet None,
    so the website sends a notice as soon as it is due) and the "back" note goes out at once, at
    any hour; turned on by the owner, they hold both as before."""

    phones = 1

    def wire(self, change=None):
        from alerts import Alerts
        from history import History
        from notify_settings import NotificationSettings

        h = History(':memory:')
        self.addCleanup(h.close)
        self.settings = NotificationSettings(h)
        for step in change or ():
            self.settings.save(step)
        self.push_channel = mock.Mock()
        self.push_channel.enqueue_notice.return_value = True
        self.push_channel.has_event.return_value = False
        self.push_channel.ready.return_value = True
        alerts = Alerts(h, self.settings, self.push_channel, clock=lambda: self.t)
        collector = SimpleNamespace(account=ACCOUNT, notify_settings=self.settings)

        def context(now):
            ctx = copy.deepcopy(self.ctx)
            ctx['quietHours'] = gh.collector_context(collector, now).get('quietHours')
            return ctx

        # 3:00 AM on this Mac's clock: inside the usual 22:00-07:00 quiet hours.
        day = time.localtime(self.t)
        self.t = time.mktime((day.tm_year, day.tm_mon, day.tm_mday + 1, 3, 0, 0, 0, 0, -1))
        self.alarm = self.make(alerts=alerts, context=context)

    def back_notes(self):
        return [
            call.args[3]
            for call in self.push_channel.enqueue_notice.call_args_list
            if call.args[2].endswith(' is back')
        ]

    def assert_nothing_waits(self):
        self.turn_on()
        self.assertIsNone(self.beats()[0]['settings']['quiet'])
        view = self.alarm.status()
        hours = view['quietHours']
        self.assertEqual((hours['enabled'], hours['usable']), (False, False))
        self.t += 330 + 900 + 1
        self.worker.sweep()
        self.assertEqual(len(self.worker.pushes), 1)  # due at 3:20 AM, sent at 3:20 AM
        self.alarm.tick()  # back at 3:20 AM: the note goes out now, not after 7 AM
        (body,) = self.back_notes()
        self.assertIn('Back at %s' % gh.clock_label(self.t), body)
        self.assertEqual(self.alarm.saved['backPending'], [])

    def test_by_default_nothing_waits_for_quiet_hours(self):
        self.wire()  # settings never changed: the defaults
        self.assertIs(self.settings.get()['quietHours']['enabled'], False)
        self.assert_nothing_waits()
        self.assertIs(self.alarm.status()['settings']['duringQuiet'], False)

    def test_quiet_hours_the_owner_turned_off_again_hold_nothing(self):
        on = {'quietHours': {'enabled': True, 'start': '22:00', 'end': '07:00'}}
        self.wire([on, {'quietHours': {'enabled': False}}])  # the times stay saved
        self.assert_nothing_waits()

    def test_quiet_hours_the_owner_turned_on_hold_as_before(self):
        self.wire([{'quietHours': {'enabled': True, 'start': '22:00', 'end': '07:00'}}])
        self.turn_on()
        quiet = self.beats()[0]['settings']['quiet']
        self.assertEqual((quiet['start'], quiet['end']), (22 * 60, 7 * 60))
        self.assertIs(self.alarm.status()['quietHours']['usable'], True)
        self.t += 330 + 900 + 1
        self.worker.sweep()
        self.alarm.tick()
        self.assertEqual(self.back_notes(), [])  # held for the owner's quiet hours
        (note,) = self.alarm.saved['backPending']
        self.assertIs(note['held'], True)
        self.t += 4 * 3600  # 7:20 AM
        self.alarm.tick()
        self.assertEqual(len(self.back_notes()), 1)
        # "Also during quiet hours": the quiet hours aren't sent.
        self.alarm.update_settings({'duringQuiet': True})
        self.alarm.tick()
        self.assertIsNone(self.beats()[-1]['settings']['quiet'])


class CopyTests(unittest.TestCase):
    """Andrew, Sep 29: no "alarm" (or "alert") in anything a user reads: problem lines, the
    page's errors, test results and the notices themselves (OFFLINE-NOTICE-SPEC)."""

    def test_no_alarm_words_in_user_text(self):
        at = T0
        texts = [gh.NEEDS_PHONE, gh.SWITCH_OFF, gh.UNAVAILABLE, gh.ONLY_WEBSITE]
        texts += [v.format(host='bloomformac.com') for v in gh.PROBLEMS.values()]
        texts += list(gh.CAUSES.values())
        for kind in gh.CONTEXT_TEXT:
            texts += list(gh.context_payload(kind, 'Studio Mac', at, 'a' * 24).values())
        texts += list(gh.standing_payload('Studio Mac', 'a' * 24).values())
        texts += list(gh.trial_payload('Studio Mac').values())
        for fault, refused in ((None, None), (None, 400), ((at, at + 600), None)):
            texts += gh.back_text('Studio Mac', at + 3600, at, at + 1200, 'lid', fault, refused)
        tests = (NATIVE / 'guardian_heartbeat.py').read_text()
        texts += re.findall(r"test\['error'\] = \(?\s*'([^']+)'", tests)
        self.assertGreater(len(texts), 40)
        for text in texts:
            if text.startswith('bloom-switch-') or text == 'overview':
                continue  # the tag and screen, never shown
            self.assertNotRegex(text, re.compile('alarm|alert', re.I))

    def test_the_final_problem_lines(self):
        self.assertEqual(
            {k: v.format(host='bloomformac.com') for k, v in gh.PROBLEMS.items()},
            {
                'unreachable': 'BloomGauge can’t reach bloomformac.com to check in, so offline '
                'notices may not reach you.',
                'server': 'BloomGauge’s website couldn’t record the last check-ins.',
                'paused': 'Offline notices are paused while bloomformac.com is under maintenance.',
                'update': 'Offline notices need a newer BloomGauge. Update BloomGauge.',
                'credentials': 'The website no longer accepts this Mac’s check-ins. Turn offline '
                'notices off and on again.',
                'full': 'The website can’t take more Macs right now. Try again later.',
                'phones': 'Can’t notify your phone: no phone gets BloomGauge notifications now. '
                'Turn them on again on your phone.',
                'gone': 'Can’t notify one of your phones: its notifications expired. Turn them '
                'on again on that phone.',
                'rejected': 'The website couldn’t use the notifications this Mac prepared. If '
                'this keeps happening, send a problem report.',
                'clock': 'Your Mac’s clock is off by more than an hour, so notifications can’t '
                'be prepared.',
                'storage': 'BloomGauge couldn’t save the offline notice settings on this Mac.',
                'switch': 'Phone is off for Offline notices in Notifications, so no notice can '
                'reach your phone.',
                'unavailable': 'bloomformac.com doesn’t offer offline notices yet. BloomGauge '
                'tries again later.',
            },
        )

    def test_the_bundled_module_names_no_staging_worker(self):
        """Review A N1: only the SHA-256 of the staging Worker's URL ships."""
        source = (NATIVE / 'guardian_heartbeat.py').read_text()
        self.assertNotIn('workers.dev', source)
        self.assertNotIn('andrewsserrao', source)


@unittest.skipUnless(shutil.which('swiftc'), 'Swift compiler required')
class SwiftLifecycleTests(unittest.TestCase):
    def test_quit_reasons(self):
        from swift_harness import compile_swift

        source = (pathlib.Path(__file__).with_name('App.swift')).read_text()
        policy = source.split('// BEGIN outside alarm lifecycle policy')[1].split(
            '// END outside alarm lifecycle policy.'
        )[0]
        policy = policy[policy.index('\n') :]
        harness = """
func fourcc(_ s:String)->UInt32 {s.utf8.reduce(0){($0<<8)|UInt32($1)}}
precondition(bloomQuitReason(fromSparkle:true,appleEventReason:fourcc("rest"))=="update")
precondition(bloomQuitReason(fromSparkle:false,appleEventReason:fourcc("rest"))=="restart")
precondition(bloomQuitReason(fromSparkle:false,appleEventReason:fourcc("rrst"))=="restart")
precondition(bloomQuitReason(fromSparkle:false,appleEventReason:fourcc("shut"))=="shutdown")
precondition(bloomQuitReason(fromSparkle:false,appleEventReason:fourcc("rsdn"))=="shutdown")
precondition(bloomQuitReason(fromSparkle:false,appleEventReason:fourcc("rlgo"))=="logout")
precondition(bloomQuitReason(fromSparkle:false,appleEventReason:fourcc("logo"))=="logout")
precondition(bloomQuitReason(fromSparkle:false,appleEventReason:nil)=="user")
precondition(bloomQuitReason(fromSparkle:false,appleEventReason:fourcc("quit"))=="user")
precondition(bloomLifecycleEvents==Set(["will-sleep","did-wake","will-power-off","will-quit"]))
print("quit reasons passed")
"""
        exe = compile_swift('import Foundation\n' + policy + harness)
        result = subprocess.run([str(exe)], capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_the_shell_sends_the_lifecycle_events(self):
        source = (pathlib.Path(__file__).with_name('App.swift')).read_text()
        for needle in (
            'NSWorkspace.willSleepNotification',
            'NSWorkspace.didWakeNotification',
            'NSWorkspace.willPowerOffNotification',
            '"/api/lifecycle/native"',
            'forHTTPHeaderField:"X-Bloom-Action"',
            'lifecycleRequest(["event":"will-quit","reason":quitReason]',
        ):
            self.assertTrue(needle in source, needle)
        self.assertEqual(set(gh.EVENTS), {'will-sleep', 'did-wake', 'will-power-off', 'will-quit'})
        self.assertEqual(set(gh.QUIT_REASONS), {'user', 'restart', 'shutdown', 'logout', 'update'})


if __name__ == '__main__':
    unittest.main()
