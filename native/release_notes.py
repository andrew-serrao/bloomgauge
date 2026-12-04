"""Bounded bundled notes, exposed only for the actual installed app version."""

import json
import pathlib
import plistlib
import re

LIMIT = 32768
VERSION = re.compile(r'\d{1,3}\.\d{1,3}\.\d{1,4}')
# A beta's number at the end of its notes id: "bloom-1.36.64-beta45" is Beta 45.
BETA = re.compile(r'(?:^|-)beta([1-9]\d{0,3})\Z')


def read_bounded(path):
    with path.open('rb') as stream:
        data = stream.read(LIMIT + 1)
    if len(data) > LIMIT:
        raise ValueError('Oversize release metadata')
    return data


def plain(value, maximum):
    return (
        isinstance(value, str)
        and 0 < len(value) <= maximum
        and value == value.strip()
        and not any(ord(char) < 32 and char not in '\n\t' for char in value)
        and '<' not in value
        and '>' not in value
    )


def snapshot(resources=None):
    root = (
        pathlib.Path(resources)
        if resources is not None
        else pathlib.Path(__file__).resolve().parent
    )
    version = 'development'
    channel = None
    try:
        info = plistlib.loads(read_bounded(root.parent / 'Info.plist'))
        value = info.get('CFBundleShortVersionString')
        version = value if isinstance(value, str) and VERSION.fullmatch(value) else 'unknown'
        channel = info.get('BloomReleaseChannel')
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError):
        pass
    result = {'installedVersion': version, 'release': None}
    try:
        notes = json.loads(read_bounded(root / 'release-notes.json'))
        if not isinstance(notes, dict) or set(notes) != {'id', 'version', 'title', 'highlights'}:
            return result
        if (
            notes['version'] != version
            or not VERSION.fullmatch(version)
            or not isinstance(notes['id'], str)
            or not re.fullmatch(r'[a-zA-Z0-9._-]{1,100}', notes['id'])
            or not plain(notes['title'], 120)
            or not isinstance(notes['highlights'], list)
            or not 1 <= len(notes['highlights']) <= 12
        ):
            return result
        for item in notes['highlights']:
            if (
                not isinstance(item, dict)
                or set(item) != {'title', 'detail'}
                or not plain(item['title'], 100)
                or not plain(item['detail'], 600)
            ):
                return result
        result['release'] = notes
        # Beta builds are known by their beta number too ("Beta 45 (1.36.64)"). Personal and
        # source builds share the notes but not the name, so they show the version alone.
        beta = BETA.search(notes['id'])
        if channel == 'beta' and beta:
            result['beta'] = int(beta.group(1))
    except (OSError, ValueError, TypeError, KeyError, RecursionError):
        pass
    return result
