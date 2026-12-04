#!/usr/bin/env python3
"""Guardian G7: an end-to-end run of offline notices (code name: outside alarm) against BK
Release's STAGING Worker.

Calls only STAGING below, never bloomformac.com. Everything else is thrown away afterwards: a
temporary data folder with its own install, VAPID key and one valid but dead Apple push
endpoint, so no phone is notified and none of the owner's keys, Keychain items or subscriptions
are read. About 10 requests in ~27 minutes:

  register -> beat -> a "going to sleep" beat (Apple-menu sleep: no deadline) -> a normal beat
  -> silence until the sweeper opens an incident (330 s + 15 min grace, sweeps every 5 min)
  -> beat (the incident comes back; the app's "back" path runs) -> beat (the ack clears it)
  -> /test -> DELETE

What to expect since the Offline notice decision (Andrew, Sep 29): every sealed push is an
ordinary one (Urgency normal, no Topic, TTL 600); the "back" note (recorded here, kind 'offline')
reads "Back at … after … offline. BloomGauge tried to notify your phone at …, but the phone's push
service refused it (HTTP 400)." (the dead endpoint); the test notification is titled
"BloomGauge · test notification".

    nice -n 10 /usr/bin/python3 native/guardian_alarm_e2e.py --out report.json
    nice -n 10 /usr/bin/python3 native/guardian_alarm_e2e.py --dry-run   # local mock, instant

Private (Guardian), not bundled and not a unit test: it waits for real time and uses the network.
"""

import argparse
import base64
import json
import os
import pathlib
import secrets
import sys
import tempfile
import threading
import time

NATIVE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(NATIVE))

import guardian_heartbeat as gh  # noqa: E402
import web_push  # noqa: E402

# BK Release's staging Worker. The bundled module keeps only its SHA-256 (Review A N1).
STAGING = 'https://bloomformac-alarm-staging.andrewsserrao.workers.dev/api/alarm/v1'
ACCOUNT = 'e2e-throwaway-account'
SWEEP = 300
MARGIN = 45


class Clock:
    """Real time for staging; for the dry run, time that jumps and a sweep of the mock."""

    def __init__(self, worker=None):
        self.skew, self.worker = 0.0, worker

    def now(self):
        return time.time() + self.skew

    def sleep(self, seconds):
        if self.worker is None:
            time.sleep(max(0, seconds))
            return
        end = self.skew + seconds
        while self.skew < end:  # the mock's sweeper runs every 5 minutes too
            self.skew = min(end, self.skew + SWEEP)
            self.worker.sweep()


class Recorder:
    """alerts.Alerts for the "back" note: recorded, never shown or pushed."""

    def __init__(self):
        self.sent = []

    def send(self, account, kind, event_id, title, body, screen='test', now=None, **kwargs):
        self.sent.append({'kind': kind, 'id': event_id, 'title': title, 'body': body})
        return 'sent'


def dead_subscription():
    """A subscription that passes every check but reaches no phone: a random Apple path."""
    _, _, ec, serialization, _ = web_push.libraries()
    key = ec.generate_private_key(ec.SECP256R1()).public_key()
    point = serialization.PublicFormat.UncompressedPoint
    raw = key.public_bytes(serialization.Encoding.X962, point)
    b64 = lambda value: base64.urlsafe_b64encode(value).decode().rstrip('=')  # noqa: E731
    return {
        'endpoint': 'https://web.push.apple.com/QE2E' + secrets.token_urlsafe(48),
        'keys': {'p256dh': b64(raw), 'auth': b64(secrets.token_bytes(16))},
    }


def summary(reply):
    """What the timeline keeps of a reply: its fields, never request bodies or secrets."""
    if not isinstance(reply, dict):
        return reply
    return json.loads(json.dumps(reply))


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('--out', type=pathlib.Path, help='Write the timeline here (JSON).')
    parser.add_argument('--dry-run', action='store_true', help='A local mock, no network.')
    args = parser.parse_args()
    certs = NATIVE / 'push_vendor' / 'certifi' / 'cacert.pem'
    if certs.is_file():
        os.environ.setdefault('SSL_CERT_FILE', str(certs))  # as the app does

    worker = server = None
    if args.dry_run:
        from test_guardian_heartbeat import FakeWorker

        clock = Clock()
        worker = FakeWorker(clock.now)
        clock.worker = worker
        server = worker.serve()
        base = 'http://127.0.0.1:%d/api/alarm/v1' % server.server_port
    else:
        clock = Clock()
        base = STAGING
        if not gh.staging(base):
            raise SystemExit('guardian_heartbeat.STAGING_SHA256 names another Worker')
    real = gh.make_transport(base)
    timeline, started = [], clock.now()

    def transport(method, url, body, headers, timeout):
        at = clock.now()
        route = url[len(base) :] or '/'
        try:
            status, payload, kept = real(method, url, body, headers, timeout)
        except Exception as error:  # a network error: recorded, then handled by the module
            call = method + ' ' + route
            timeline.append({'t': round(at - started), 'call': call, 'error': type(error).__name__})
            raise
        timeline.append(
            {
                't': round(at - started),
                'call': method + ' ' + route,
                'status': status,
                'retryAfter': kept.get('Retry-After'),
                'reply': summary(gh._json(payload)),
            }
        )
        return status, payload, kept

    notes = []

    def note(step, **fields):
        entry = {'t': round(clock.now() - started), 'step': step, **fields}
        notes.append(entry)
        print(json.dumps(entry), flush=True)

    with tempfile.TemporaryDirectory(prefix='bloom-alarm-e2e-') as temp:
        folder = pathlib.Path(temp)
        push = web_push.WebPush(folder, clock=clock.now)
        push.configure_contact('https://bloomgauge.io')  # throwaway keys in the temp folder
        subscription = dead_subscription()
        push.subscribe(ACCOUNT, subscription)
        if worker is not None:
            worker.push_codes[subscription['endpoint']] = 400  # like a dead token
        recorder = Recorder()
        ctx = {
            'account': ACCOUNT,
            'name': 'E2E Mac',
            'verdict': 'earning',
            'quietHours': {'enabled': False, 'start': '22:00', 'end': '07:00'},
        }
        alarm = gh.OutsideAlarm(
            folder,
            push=push,
            alerts=recorder,
            context=lambda now: dict(ctx),
            version=json.loads((NATIVE / 'release-notes.json').read_text())['version'],
            transport=transport,
            base=base,
            clock=clock.now,
            system={
                'root': lambda: {
                    'sleepReason': 'Software Sleep',
                    'lidClosed': False,
                    'lidSleeps': True,
                },
                'battery': lambda: {'onBattery': False, 'percent': 100},
                'boot': lambda: None,
                # This Mac doesn't really sleep: the silence below is a stopped process, so the
                # first check-in after it goes out at once (no wait for a full wake).
                'sleep': lambda: started - 86400,
            },
        )

        def calls():
            return len(timeline)

        # 1. Register and the first check-in (with the standing sealed alert).
        alarm.enable(True)
        alarm.tick()
        view = alarm.status()
        note('on', phase=view['phase'], state=view['state'], alertAt=view['alertAt'])

        # 2. Apple-menu sleep: quiet on purpose, no deadline.
        alarm.lifecycle('will-sleep')
        note('going to sleep', expectWithinSec=alarm.run['lastExpect'], armed=alarm.run['armed'])

        # 3. Awake again: a normal check-in, then silence.
        clock.sleep(20)
        alarm.lifecycle('did-wake')
        alarm.tick()
        due = alarm.run['alertAt']
        note('normal check-in', expectWithinSec=alarm.run['lastExpect'], alertAt=due)

        # 4. Silence until one sweep after the deadline (expected + grace).
        wait = (due or clock.now() + 1230) + SWEEP + MARGIN - clock.now()
        note('silent', seconds=round(wait))
        clock.sleep(wait)

        # 5. Back: the reply carries the incident; the app acknowledges it and says it's back.
        seen = None
        for attempt in range(3):
            before = calls()
            alarm.tick()
            replies = [e.get('reply') or {} for e in timeline[before:]]
            seen = next((r.get('incident') for r in replies if r.get('incident')), None)
            if seen:
                break
            note('no incident yet', attempt=attempt + 1)
            clock.sleep(SWEEP)
            alarm.run['beatNow'] = True
        note('back', incident=seen, backNotes=recorder.sent, incidents=alarm.timeline())

        # 6. The next check-in carries the ack (after a second sighting when no alert went out);
        # the incident should then be gone.
        cleared = False
        for attempt in range(2):
            clock.sleep(5)
            alarm.run['beatNow'] = True
            alarm.tick()
            cleared = (timeline[-1].get('reply') or {}).get('incident', 'missing') is None
            if cleared:
                break
        note('acknowledged', cleared=cleared, ack=alarm.saved.get('ack'))

        # 7. A test through the website (to the dead endpoint), then 8. delete everything.
        alarm.test()
        clock.sleep(1)
        alarm.tick()
        note('test', test=alarm.status()['test'])
        alarm.disable()
        alarm.tick()
        view = alarm.status()
        note('off', phase=view['phase'], deletedAt=view['deletion']['deletedAt'])
        alarm.stop.set()
        push.stop.set()

    if server is not None:
        server.shutdown()
        server.server_close()
    report = {
        'base': base,
        'startedAt': started,
        'calls': len(timeline),
        'timeline': timeline,
        'steps': notes,
    }
    print(json.dumps({'calls': report['calls']}), flush=True)
    if args.out:
        args.out.write_text(json.dumps(report, indent=2) + '\n')
    return 0


if __name__ == '__main__':
    threading.current_thread().name = 'bloom-alarm-e2e'
    sys.exit(main())
