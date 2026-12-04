#!/usr/bin/env python3
"""Day-one probe: does Darkbloom return more earnings history, or a summary, for this Mac's own login?

Read-only. About 7 GET requests, spaced --gap seconds apart (the earnings feed caches for 20 s).
Reads the Darkbloom login (~/.darkbloom/auth_token) only to send it as a Bearer header to
api.darkbloom.dev. It never prints or saves the token, never follows redirects, never sends
anything but GET, and stops at the first HTTP 429. It prints and saves status codes, JSON key
names, row counts, ids and timestamps. It saves no dollar amounts and no account or provider ids.

  python3 tools/data-checks/day_one_probe.py --out ~/Documents/day-one-probe.json
"""
import argparse
import json
import pathlib
import sys
import time
import urllib.error
import urllib.parse
import urllib.request


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def get(opener, base, token, path, params):
    url = base + path + ('?' + urllib.parse.urlencode(params) if params else '')
    request = urllib.request.Request(url, headers={
        'Authorization': 'Bearer ' + token,
        'Accept': 'application/json',
        'User-Agent': 'BloomDashboard/1.14',
    })
    try:
        with opener.open(request, timeout=20) as response:
            return response.status, response.read(4 * 1024 * 1024)
    except urllib.error.HTTPError as error:
        return error.code, error.read(2000)
    except Exception as error:  # no network, timeout: report the kind only
        return 0, type(error).__name__.encode()


def keys_of(value, depth=0):
    """Key names only, two levels deep. Lists show their length."""
    if isinstance(value, dict):
        return {k: (keys_of(v, depth + 1) if depth < 2 else type(v).__name__) for k, v in value.items()}
    if isinstance(value, list):
        return 'list[%d]' % len(value)
    return type(value).__name__


def summarize(status, body, known_ids):
    out = {'status': status, 'bytes': len(body)}
    try:
        data = json.loads(body)
    except ValueError:
        out['body'] = body[:200].decode('utf-8', 'replace') if status >= 400 else 'not json'
        return out
    if status >= 400:
        out['error'] = json.dumps(data)[:200]
        return out
    out['keys'] = keys_of(data)
    rows = data.get('earnings') if isinstance(data, dict) else None
    if isinstance(rows, list):
        ids = [r.get('id') for r in rows if isinstance(r, dict) and isinstance(r.get('id'), int)]
        times = sorted(str(r.get('created_at')) for r in rows if isinstance(r, dict) and r.get('created_at'))
        out.update(
            rows=len(rows),
            id_min=min(ids) if ids else None,
            id_max=max(ids) if ids else None,
            oldest=times[0] if times else None,
            newest=times[-1] if times else None,
        )
        for name in ('history_limit', 'recent_count', 'count'):
            if isinstance(data.get(name), (int, float)):
                out[name] = data[name]
        if known_ids is not None:
            out['ids_not_in_baseline'] = len(set(ids) - known_ids)
        out['_ids'] = ids
    elif isinstance(data, dict):
        # Summary and fleet answers: counts are fine to keep, money is not.
        out['jobs_and_counts'] = {
            k: v for k, v in data.items()
            if isinstance(v, (int, float)) and ('jobs' in k or k.endswith('count'))
        }
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--out', required=True)
    ap.add_argument('--base', default='https://api.darkbloom.dev')
    ap.add_argument('--token-path', default=str(pathlib.Path.home() / '.darkbloom/auth_token'))
    ap.add_argument('--gap', type=float, default=25.0)
    args = ap.parse_args()
    token = pathlib.Path(args.token_path).read_text().strip()
    if not token or '\n' in token:
        sys.exit('The login file is empty or not a single token.')
    opener = urllib.request.build_opener(NoRedirect())
    E = '/v1/provider/account-earnings'
    results, base_ids = [], None
    plan = [
        ('baseline limit=1000', E, {'limit': 1000}),
        ('limit=5000', E, {'limit': 5000}),
        ('limit=1000 offset=1000', E, {'limit': 1000, 'offset': 1000}),
        ('limit=1000 before_id=<oldest baseline id>', E, 'before'),
        ('limit=1000 page=2', E, {'limit': 1000, 'page': 2}),
        ('me/summary', '/v1/me/summary', None),
        ('me/providers', '/v1/me/providers', None),
    ]
    for i, (label, path, params) in enumerate(plan):
        if params == 'before':
            if not base_ids:
                results.append({'label': label, 'skipped': 'no baseline ids'})
                continue
            params = {'limit': 1000, 'before_id': min(base_ids)}
        if i:
            time.sleep(args.gap)
        status, body = get(opener, args.base, token, path, params)
        item = summarize(status, body, base_ids)
        item['label'] = label
        ids = item.pop('_ids', None)
        if i == 0 and ids:
            base_ids = set(ids)
        results.append(item)
        print(label, '->', json.dumps({k: v for k, v in item.items() if k != 'label'})[:400])
        if status == 429:
            print('HTTP 429: stopping.')
            break
    pathlib.Path(args.out).expanduser().write_text(json.dumps(results, indent=1))
    print('Saved', args.out)


if __name__ == '__main__':
    main()
