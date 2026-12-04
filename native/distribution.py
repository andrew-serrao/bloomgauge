"""Operator-only Developer ID preflight and resumable DMG notarization.

Credentials stay in Keychain, or in an App Store Connect API key file that only the
operator's account can read (see api_key()). This tool does not install or publish BloomGauge.
Submission receipts bind Apple's job to exact bytes; a pending job is never
silently resubmitted. Run finish again after Apple has processed the upload.
"""

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import uuid


def run(command, timeout=55, json_output=False):
    result = subprocess.run(command, capture_output=True, text=True, timeout=timeout)
    if result.returncode:
        # Apple output may contain account details; keep it out of shared logs.
        raise RuntimeError(
            f'{Path(command[0]).name} {command[1]} failed (exit {result.returncode}).'
        )
    return result.stdout if json_output else result.stdout + result.stderr


# Durable fallback for notarization credentials. A Keychain profile has vanished several times
# since macOS 27, so an App Store Connect API key file can be used instead:
#   ~/.appstoreconnect/bloom-notary.json  {"keyId": "...", "issuerId": "..."}  (IDs only, not secret;
#   leave issuerId out for an Individual API key)
#   ~/.appstoreconnect/private_keys/AuthKey_<keyId>.p8  (mode 600, never read by this tool)
# When both are present they are used; otherwise the Keychain profile is.
API_KEY_DIR = Path(os.environ.get('BLOOM_NOTARY_KEY_DIR', str(Path.home() / '.appstoreconnect')))


def api_key():
    config = API_KEY_DIR / 'bloom-notary.json'
    if not config.is_file() or config.is_symlink():
        return None
    data = json.loads(config.read_text())
    # issuerId is only for Team API keys; Individual API keys have none (notarytool: "Do not provide").
    key_id, issuer = data.get('keyId', ''), data.get('issuerId') or ''
    if not re.fullmatch(r'[A-Z0-9]{8,12}', key_id) or (issuer and not re.fullmatch(r'[0-9a-f-]{36}', issuer)):
        raise RuntimeError('bloom-notary.json needs keyId (and issuerId for a Team key) from App Store Connect.')
    key = API_KEY_DIR / 'private_keys' / f'AuthKey_{key_id}.p8'
    if not key.is_file() or key.is_symlink():
        raise RuntimeError('The API key file named in bloom-notary.json is missing.')
    if key.stat().st_mode & 0o077:
        raise RuntimeError('The API key file must be readable only by you (chmod 600).')
    return ['--key', str(key), '--key-id', key_id, *(['--issuer', issuer] if issuer else [])]


def auth(profile):
    """notarytool credential arguments: the API key file if configured, else the Keychain profile."""
    key = api_key()
    if key:
        return key
    if not profile:
        raise RuntimeError(
            'Set BLOOM_NOTARY_PROFILE to an existing Keychain profile (or configure the API key file); do not pass a password.'
        )
    return ['--keychain-profile', profile]


def preflight(identity, profile=None):
    rows = []
    identities = run(['/usr/bin/security', 'find-identity', '-v', '-p', 'codesigning'])
    matches = re.findall(r'\b([0-9A-Fa-f]{40})\s+"(Developer ID Application:[^"\n]+)"', identities)
    valid = any(identity in (fingerprint, name) for fingerprint, name in matches)
    rows.append({'check': 'Developer ID Application identity', 'passed': valid})
    for tool in ('notarytool', 'stapler'):
        try:
            run(['/usr/bin/xcrun', '--find', tool])
            found = True
        except (RuntimeError, subprocess.TimeoutExpired):
            found = False
        rows.append({'check': tool, 'passed': found})
    try:
        credentials = auth(profile)
    except (OSError, ValueError, RuntimeError):
        credentials = None
    if credentials:
        try:
            run(['/usr/bin/xcrun', 'notarytool', 'history', *credentials, '--output-format', 'json'])
            authenticated = True
        except (RuntimeError, subprocess.TimeoutExpired):
            authenticated = False
        label = 'API key' if credentials[0] == '--key' else 'Keychain'
        rows.append({'check': f'{label} notarization authentication', 'passed': authenticated})
    else:
        rows.append({'check': 'Keychain notarization profile configured', 'passed': False})
    return {
        'checks': rows,
        'ready': all(row['passed'] for row in rows),
        'validDeveloperIdIdentities': len(matches),
    }


def sha256(path):
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def signature(dmg):
    run(['/usr/bin/codesign', '--verify', '--strict', str(dmg)])
    details = run(['/usr/bin/codesign', '-dv', '--verbose=4', str(dmg)])
    if 'Authority=Developer ID Application:' not in details:
        raise RuntimeError(
            'The DMG must be signed with Developer ID Application before submission.'
        )


def receipt_path(dmg):
    return dmg.with_suffix('.notarization.json')


def save_receipt(path, data, *, create=False):
    if path.is_symlink():
        raise RuntimeError('Refusing a symlink submission receipt.')
    if create:
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        temporary = None
    else:
        descriptor, temporary = tempfile.mkstemp(prefix=path.name + '.', dir=path.parent)
    try:
        with os.fdopen(descriptor, 'w') as stream:
            json.dump(data, stream, indent=2)
            stream.write('\n')
            stream.flush()
            os.fsync(stream.fileno())
        if temporary:
            os.replace(temporary, path)
    finally:
        if temporary and os.path.exists(temporary):
            os.unlink(temporary)


def valid_job(value):
    try:
        return isinstance(value, str) and str(uuid.UUID(value)) == value.lower()
    except ValueError:
        return False


def submit(dmg, profile):
    receipt = receipt_path(dmg)
    if receipt.exists() or receipt.is_symlink():
        raise RuntimeError(
            'A submission receipt already exists. Use finish; do not rebuild or resubmit this artifact.'
        )
    signature(dmg)
    data = {
        'schema': 'bloom-notarization-v1',
        'artifact': dmg.name,
        'submittedSha256': sha256(dmg),
        'submissionId': None,
        'status': 'Upload started',
        'startedAt': datetime.now(timezone.utc).isoformat(),
        'verified': False,
    }
    # Preserve uncertainty if the upload succeeds but its response is lost.
    save_receipt(receipt, data, create=True)
    output = run(
        [
            '/usr/bin/xcrun',
            'notarytool',
            'submit',
            str(dmg),
            *auth(profile),
            '--output-format',
            'json',
            '--no-wait',
        ],
        timeout=300,
        json_output=True,
    )
    response = json.loads(output)
    job = response.get('id', '')
    if not valid_job(job):
        raise RuntimeError(
            'No valid submission ID returned. Check Apple history before attempting another upload.'
        )
    data.update(submissionId=job, status='Submitted')
    save_receipt(receipt, data)
    return {
        'status': 'Submitted',
        'submissionId': job,
        'receipt': receipt.name,
        'next': 'Run finish with the same DMG and Keychain profile after Apple processes it.',
    }


def finish(dmg, profile):
    receipt = receipt_path(dmg)
    if receipt.is_symlink():
        raise RuntimeError('Refusing a symlink submission receipt.')
    data = json.loads(receipt.read_text())
    if data.get('schema') != 'bloom-notarization-v1' or data.get('artifact') != dmg.name:
        raise RuntimeError('Submission receipt does not match this artifact.')
    if sha256(dmg) not in (data.get('submittedSha256'), data.get('stapledSha256')):
        raise RuntimeError('DMG changed since submission. Do not staple or publish this artifact.')
    job = data.get('submissionId')
    if not valid_job(job):
        raise RuntimeError(
            'Upload outcome is uncertain. Inspect notarytool history and reconcile its receipt before retrying.'
        )
    signature(dmg)
    response = json.loads(
        run(
            [
                '/usr/bin/xcrun',
                'notarytool',
                'info',
                job,
                *auth(profile),
                '--output-format',
                'json',
            ],
            json_output=True,
        )
    )
    if response.get('id') != job:
        raise RuntimeError('Apple returned a different submission ID.')
    data['status'] = response.get('status', 'Unknown')
    save_receipt(receipt, data)
    if data['status'] != 'Accepted':
        return {'status': data['status'], 'verified': False, 'submissionId': job}
    run(['/usr/bin/xcrun', 'stapler', 'staple', str(dmg)])
    data['stapledSha256'] = sha256(dmg)
    save_receipt(receipt, data)
    run(['/usr/bin/xcrun', 'stapler', 'validate', str(dmg)])
    run(['/usr/bin/codesign', '--verify', '--strict', str(dmg)])
    run(
        [
            '/usr/sbin/spctl',
            '--assess',
            '--type',
            'open',
            '--context',
            'context:primary-signature',
            str(dmg),
        ]
    )
    data.update(verified=True, verifiedAt=datetime.now(timezone.utc).isoformat())
    save_receipt(receipt, data)
    dmg.with_suffix('.dmg.sha256').write_text(f'{data["stapledSha256"]}  {dmg.name}\n')
    return {
        'status': 'Accepted',
        'verified': True,
        'sha256': data['stapledSha256'],
        'next': 'Run release_check.py against these exact bytes, then test the real downloaded installer on an independent Mac.',
    }


def installer_readme(path, signed):
    text = path.read_text()
    if signed:
        text = text.replace(
            'DEVELOPER PREVIEW. This build is not yet Apple-notarized or approved for public distribution.\n'
            'Do not bypass Gatekeeper to distribute this preview. A signed, notarized beta follows Apple Developer ID setup and independent Mac testing.',
            'This app is signed with Apple Developer ID.\n'
            'If macOS blocks it, do not turn off security protections; download it again from '
            'bloomgauge.io or email support@bloomgauge.io.',
        )
        text = text.replace(
            'this preview is not notarized.',
            'official downloads are notarized by Apple.',
        )
    return text


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    check = commands.add_parser('preflight')
    check.add_argument('--identity', default=os.environ.get('BLOOM_SIGN_IDENTITY', ''))
    check.add_argument('--profile', default=os.environ.get('BLOOM_NOTARY_PROFILE', ''))
    for verb in ('submit', 'finish'):
        command = commands.add_parser(verb)
        command.add_argument('--dmg', type=Path, required=True)
        command.add_argument('--profile', default=os.environ.get('BLOOM_NOTARY_PROFILE', ''))
    notes = commands.add_parser('installer-notes')
    notes.add_argument('--signed', action='store_true')
    notes.add_argument('--source', type=Path, required=True)
    args = parser.parse_args()
    try:
        if args.command == 'installer-notes':
            print(installer_readme(args.source, args.signed), end='')
            return 0
        if args.command == 'preflight':
            result = preflight(args.identity, args.profile)
            code = 0 if result['ready'] else 2
        else:
            auth(args.profile)  # fails early when neither credential is configured
            if args.dmg.is_symlink() or not args.dmg.is_file() or args.dmg.suffix != '.dmg':
                raise RuntimeError('Choose a regular DMG file, not a symlink.')
            result = (submit if args.command == 'submit' else finish)(
                args.dmg.absolute(), args.profile
            )
            code = (
                0
                if result.get('verified') or args.command == 'submit'
                else 3
                if result['status'] == 'In Progress'
                else 1
            )
        print(json.dumps(result, indent=2))
        return code
    except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as error:
        print(str(error), file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
