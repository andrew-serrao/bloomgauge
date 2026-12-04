"""release_check.guardian_bundle (Review W2-B S2): a private build must carry Guardian, both its
modules and its screens in the web bundle; only the public tree, marked by native/PUBLIC_TREE or
BLOOM_PUBLIC_TREE=1, passes without them. Runs on fake bundles in a scratch folder."""

import inspect
import os
import pathlib
import tempfile
import unittest
from unittest import mock

import release_check

NATIVE = pathlib.Path(__file__).resolve().parent
ROOT = NATIVE.parent
LISTED = ['collector.py', 'guardian_fit.py', 'guardian_modes.py', 'guardian_verdict.py']
# What Vite 8's minified bundle holds (Lightning CSS for guardian-why.css, Rolldown's Oxc minifier
# for lib/guardian-keep-earning.ts, which quotes with backticks), and what shared code
# (lib/guide-content.ts, lib/whats-changed.ts) puts there in every build.
WHY_CSS = '.guardian-chain{gap:0;display:grid}.guardian-link{position:relative}'
KEEP_JS = 'const n=(e,t)=>({action:`keep-earning`,requestId:t,enabled:e});'
SHARED_CSS = '.panel{padding:16px}'
SHARED_JS = 'const e=`keep-earning-2026-10`,g=[{id:`keep-earning`,title:`Keep your Mac earning`}];'


class GuardianBundleTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = pathlib.Path(temp.name)
        self.native = self.root / 'native'
        self.native.mkdir()
        (self.native / 'bundle-resources.txt').write_text('telemetry\n' + '\n'.join(LISTED) + '\n')
        patcher = mock.patch.object(release_check, 'NATIVE', self.native)
        patcher.start()
        self.addCleanup(patcher.stop)
        environ = mock.patch.dict(os.environ)
        environ.start()
        self.addCleanup(environ.stop)
        os.environ.pop('BLOOM_PUBLIC_TREE', None)
        self.apps = 0

    def app(self, modules=LISTED, css=(SHARED_CSS, WHY_CSS), js=(SHARED_JS, KEEP_JS)):
        self.apps += 1
        app = self.root / ('BloomGauge %d.app' % self.apps)
        resources = app / 'Contents' / 'Resources'
        (resources / 'web' / 'assets').mkdir(parents=True)
        for name in modules:
            (resources / name).write_text('# %s\n' % name)
        (resources / 'web' / 'index.html').write_text('<!doctype html><title>BloomGauge</title>')
        for k, text in enumerate(css):
            (resources / 'web' / 'assets' / ('index-%d.css' % k)).write_text(text)
        for k, text in enumerate(js):
            (resources / 'web' / 'assets' / ('index-%d.js' % k)).write_text(text)
        return app

    def fails(self, app):
        with self.assertRaises(RuntimeError) as caught:
            release_check.guardian_bundle(app)
        return str(caught.exception)

    def test_a_complete_private_build_passes(self):
        screens = ['the Keep this Mac earning card', 'the Why not earning? screen']
        self.assertEqual(
            release_check.guardian_bundle(self.app()),
            {'guardianModules': 3, 'guardianScreens': screens},
        )
        # Another minifier's quotes (esbuild: double quotes) or none of its spacing rules.
        for js in ('({action:"keep-earning",requestId:t})', "({ action: 'keep-earning' })"):
            detail = release_check.guardian_bundle(self.app(js=(js,)))
            self.assertEqual(detail['guardianModules'], 3)

    def test_a_private_build_missing_a_module_fails(self):
        error = self.fails(self.app(modules=LISTED[:-1]))
        self.assertIn('This build lacks Guardian (guardian_verdict.py).', error)
        self.assertIn('Only the public tree (native/PUBLIC_TREE or BLOOM_PUBLIC_TREE=1)', error)
        error = self.fails(self.app(modules=['collector.py']))  # a lost or partial checkout
        self.assertIn('guardian_fit.py, guardian_modes.py, guardian_verdict.py', error)

    def test_a_private_build_missing_the_private_ui_fails(self):
        error = self.fails(self.app(css=(SHARED_CSS,)))
        self.assertIn('The web bundle lacks Guardian (the Why not earning? screen).', error)
        error = self.fails(self.app(js=(SHARED_JS,)))  # shared code's "keep-earning" isn't it
        self.assertIn('The web bundle lacks Guardian (the Keep this Mac earning card).', error)
        # The public tree's UI build: the optional parts match nothing.
        error = self.fails(self.app(css=(SHARED_CSS,), js=(SHARED_JS,)))
        self.assertIn('the Why not earning? screen, the Keep this Mac earning card', error)
        # A longer class that starts the same (.guardian-chain-intro) is not the mark.
        error = self.fails(self.app(css=('.guardian-chain-intro{margin:0}',)))
        self.assertIn('the Why not earning? screen', error)

    def test_a_build_list_without_guardian_fails(self):
        (self.native / 'bundle-resources.txt').write_text('collector.py\nguardian_fit.py\n')
        error = self.fails(self.app())
        self.assertIn('no longer lists guardian_modes.py, guardian_verdict.py', error)

    def test_only_the_public_tree_passes_without_guardian(self):
        bare = self.app(modules=['collector.py'], css=(SHARED_CSS,), js=(SHARED_JS,))
        self.fails(bare)
        for flag in ('0', '', 'yes'):
            os.environ['BLOOM_PUBLIC_TREE'] = flag
            self.fails(bare)
        os.environ['BLOOM_PUBLIC_TREE'] = '1'
        public = {'guardian': 'not required (public tree)', 'guardianModules': 0}
        self.assertEqual(release_check.guardian_bundle(bare), public)
        os.environ.pop('BLOOM_PUBLIC_TREE')
        (self.native / 'PUBLIC_TREE').write_text('')  # what the public sync writes
        self.assertEqual(release_check.guardian_bundle(bare), public)

    def test_the_marks_are_the_ones_the_private_ui_sources_carry(self):
        """The real guardian-why.css and lib/guardian-keep-earning.ts pass as the web bundle, so a
        rename there fails here, not only at release time."""
        sources = (
            ROOT / 'components/dashboard/guardian-why.css',
            ROOT / 'lib/guardian-keep-earning.ts',
        )
        if not all(p.is_file() for p in sources):
            self.skipTest('the public tree has no Guardian screens')
        app = self.app(css=(sources[0].read_text(),), js=(sources[1].read_text(),))
        self.assertEqual(release_check.guardian_bundle(app)['guardianModules'], 3)

    def test_the_release_check_runs_it_with_the_artifact_checks(self):
        main = inspect.getsource(release_check.main)
        line = "okay = checks.check('guardian-bundle', lambda: guardian_bundle(app)) and okay"
        self.assertIn(line, main)
        self.assertLess(main.index(line), main.index("checks.check('updater-bundle'"))


if __name__ == '__main__':
    unittest.main()
