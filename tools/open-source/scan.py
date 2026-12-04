#!/usr/bin/env python3
"""Fail if a folder (the public copy) holds secrets or private markers.

Usage: python3 -I tools/open-source/scan.py <folder>
Exit 1 on any finding. Test placeholders (test.ts.net, /Users/person, sk-live-...
fakes in tests) are allowed; see ALLOW.
"""
import pathlib, re, sys

PATTERNS = {
    'private key': r'-----BEGIN [A-Z ]*PRIVATE KEY',
    'AWS key': r'AKIA[0-9A-Z]{16}',
    'GitHub token': r'gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{40,}',
    'Slack token': r'xox[baprs]-[A-Za-z0-9]{10,}-[A-Za-z0-9-]{10,}',
    'Anthropic/OpenAI key': r'sk-(ant-|proj-)[A-Za-z0-9_-]{20,}',
    'Google key': r'AIza[0-9A-Za-z_-]{35}',
    'JWT': r'eyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}',
    'Apple team id': r'L64D92N48P',
    'personal email': r'andrewsserrao@gmail\.com',
    'home folder': r'/Users/andrew(serrao)?\b',
    'old GitHub login': r'github\.com/cookder\b',
    'real tailnet': r'\b(?!(test|example|tail|tail1|tail1234|tailnet|private|studio\.test|[a-z]))[a-z0-9-]+\.ts\.net\b',
    'Slack user id': r'\bU0[A-Z0-9]{8,}\b',
}
BAD_NAMES = re.compile(r'(^|/)(\.env(\..*)?|.*\.(pem|p12|p8|key|mobileprovision|sqlite3?|db)|\.notarization\.json)$')
ALLOW_DIRS = {'node_modules', '.git'}


def main(root):
    root = pathlib.Path(root)
    rules = {k: re.compile(v) for k, v in PATTERNS.items()}
    findings = []
    for path in sorted(root.rglob('*')):
        rel = path.relative_to(root).as_posix()
        if any(part in ALLOW_DIRS for part in path.parts) or not path.is_file():
            continue
        if BAD_NAMES.search(rel):
            findings.append(f'{rel}: credential-like or database file name')
            continue
        if rel.endswith('tools/open-source/scan.py'):
            continue
        data = path.read_bytes()
        if b'\0' in data[:8000]:
            continue
        text = data.decode('utf-8', 'replace')
        for name, rule in rules.items():
            for match in rule.finditer(text):
                line = text.count('\n', 0, match.start()) + 1
                findings.append(f'{rel}:{line}: {name}')
    for item in findings:
        print(item)
    print(f'{len(findings)} finding(s)')
    return 1 if findings else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1]))
