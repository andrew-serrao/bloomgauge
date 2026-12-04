"""Every local module a bundled module imports must itself be bundled."""

import ast
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

NATIVE = Path(__file__).resolve().parent


def bundled():
    lines = (NATIVE / 'bundle-resources.txt').read_text().splitlines()
    return {line.strip() for line in lines if line.strip() and not line.startswith('#')}


def public_tree():
    """The public tree says so, as build-app.sh reads it: native/PUBLIC_TREE (the public sync
    writes it) or BLOOM_PUBLIC_TREE=1. Only it may lack Guardian's private modules."""
    return os.environ.get('BLOOM_PUBLIC_TREE') == '1' or (NATIVE / 'PUBLIC_TREE').exists()


def local_imports(path):
    names = set()
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.Import):
            names.update(alias.name.split('.')[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            names.add(node.module.split('.')[0])
    return {name + '.py' for name in names if (NATIVE / (name + '.py')).is_file()}


class BundleResourceTests(unittest.TestCase):
    def test_bundled_modules_only_import_bundled_modules(self):
        resources = bundled()
        missing, lost = {}, []
        for name in sorted(r for r in resources if r.endswith('.py')):
            if not (NATIVE / name).is_file():
                # Only the public tree may lack Guardian's modules (build-app.sh skips them there).
                if not (name.startswith('guardian_') and public_tree()):
                    lost.append(name)
                continue
            absent = local_imports(NATIVE / name) - resources
            if absent:
                missing[name] = sorted(absent)
        self.assertEqual(lost, [], 'Listed in native/bundle-resources.txt, missing from this tree')
        self.assertEqual(missing, {}, 'Add these modules to native/bundle-resources.txt')

    def test_only_a_tree_marked_public_builds_without_guardian(self):
        """build-app.sh's copy loop (run as written, on a scratch tree; Review W2-B S2). Only the
        public tree, marked by native/PUBLIC_TREE or BLOOM_PUBLIC_TREE=1, skips Guardian's
        modules, with a note. Any other tree missing one it lists (or all of them: a lost or
        partial checkout) fails; a tree marked public that has them fails; every other listed
        file must exist."""
        script = (NATIVE / 'build-app.sh').read_text()
        start = script.index("# Guardian's modules")
        end = script.index('done < "$project_dir/native/bundle-resources.txt"') + len(
            'done < "$project_dir/native/bundle-resources.txt"'
        )
        loop = 'set -euo pipefail\n' + script[start:end] + '\n'

        def run(files, listed, marker=False, flag=None):
            with tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                (root / 'native').mkdir()
                (root / 'out').mkdir()
                for name in files:
                    (root / 'native' / name).write_text('# %s\n' % name)
                if marker:
                    (root / 'native' / 'PUBLIC_TREE').write_text('')
                (root / 'native' / 'bundle-resources.txt').write_text('\n'.join(listed) + '\n')
                env = dict(os.environ, project_dir=str(root), resources=str(root / 'out'),
                           runtime_dir=str(root))  # fmt: skip
                env.pop('BLOOM_PUBLIC_TREE', None)
                if flag is not None:
                    env['BLOOM_PUBLIC_TREE'] = flag
                result = subprocess.run(
                    ['/bin/zsh', '-c', 'project_dir=$project_dir; ' + loop],
                    env=env,
                    capture_output=True,
                    text=True,
                    timeout=30,
                )
                copied = sorted(p.name for p in (root / 'out').iterdir())
                return result.returncode, copied, result.stderr

        listed = ['collector.py', 'guardian_budget.py', 'guardian_verdict.py']
        guardian = ['guardian_budget.py', 'guardian_verdict.py']
        for how in ({'marker': True}, {'flag': '1'}):  # the public tree
            with self.subTest(**how):
                code, copied, err = run(['collector.py'], listed, **how)
                self.assertEqual((code, copied), (0, ['collector.py']), err)
                self.assertIn('Skipping guardian_budget.py', err)
                self.assertIn('Skipping guardian_verdict.py', err)
        code, copied, err = run(['collector.py', 'guardian_budget.py'], listed)  # one missing
        self.assertNotEqual(code, 0)
        self.assertIn('Missing private module native/guardian_verdict.py', err)
        self.assertIn('Only the public tree (native/PUBLIC_TREE or BLOOM_PUBLIC_TREE=1)', err)
        for flag in (None, '0', ''):  # every one missing, and not marked public
            with self.subTest(flag=flag):
                code, copied, err = run(['collector.py'], listed, flag=flag)
                self.assertNotEqual(code, 0)
                self.assertIn('Missing private module native/guardian_budget.py', err)
                self.assertNotIn('Skipping', err)
        code, copied, err = run(['collector.py', *guardian], listed)  # the private tree
        self.assertEqual((code, copied), (0, sorted(listed)), err)
        for how in ({'marker': True}, {'flag': '1'}):  # marked public, but has Guardian
            with self.subTest(public_with_guardian=how):
                code, copied, err = run(['collector.py', *guardian], listed, **how)
                self.assertNotEqual(code, 0)
                self.assertIn('marked public', err)
                self.assertEqual(copied, [])
        code, copied, err = run(guardian, listed)
        self.assertNotEqual(code, 0)  # a shared file is never skipped...
        code, copied, err = run([], listed, marker=True)
        self.assertNotEqual(code, 0)  # ...not even in the public tree


if __name__ == '__main__':
    unittest.main()
