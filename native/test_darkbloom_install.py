"""The verified Darkbloom install (darkbloom_install.py; SPEC-DARKBLOOM-SETUP §3, §8, §12).

Every test runs in a temporary HOME with fake_darkbloom.SetupDarkbloom's runner (fake codesign,
spctl and Darkbloom; real tar only inside the temporary HOME) and a fake opener: no network,
never the real ~/.darkbloom."""

import inspect
import json
import os
import pathlib
import shutil
import subprocess
import tarfile
import tempfile
import threading
import time
import unittest
import urllib.error
from unittest import mock

import darkbloom_install as di
from fake_darkbloom import SMOKE_ENV, FakeOpener, SetupDarkbloom, fake_app, make_bundle, sign


class Base(unittest.TestCase):
    def setUp(self):
        self.mac = SetupDarkbloom('not-installed')
        self.addCleanup(self.mac.close)
        self.home = self.mac.home

    def bundle(self, **kwargs):
        data, release = make_bundle(self.home.parent / 'src', **kwargs)
        return data, release

    def install(self, data, release, consented=None, **kwargs):
        opener = kwargs.pop('opener', None) or FakeOpener(release, data)
        return di.install(
            self.home,
            self.mac.run,
            consented or release['bundle_hash'],
            opener,
            **kwargs,
        )

    def refused(self, code, data, release, consented=None, **kwargs):
        with self.assertRaises(di.InstallFailed) as caught:
            self.install(data, release, consented, **kwargs)
        self.assertEqual(caught.exception.code, code, caught.exception.detail)
        self.assertFalse(os.path.lexists(self.home / '.darkbloom/Darkbloom.app'))
        self.assertEqual(self.staging(), [])  # the staging folder is always removed
        return caught.exception

    def staging(self):
        base = self.home / '.darkbloom'
        return sorted(p.name for p in base.iterdir() if p.name.startswith('.bloomgauge')) if base.exists() else []


class ReleaseTests(unittest.TestCase):
    good = {
        'version': '0.9.12',
        'platform': 'macos-arm64',
        'url': 'https://pub-3d1cb668259340eeb2276e1d375c846d.r2.dev/releases/v0.9.12/x.tar.gz',
        'bundle_hash': 'de45fcbd68411862c712615bb8cd375806bf395f9ce08e1f34a13404d26d181a',
        'binary_hash': '61cef29b9c355fd349910ca5fdea5742967f661763ffab2ff3ac2bfc88e4fb6b',
        'metallib_hash': '38ceb8a1113b373ccaa89355d895fc8ded3bafc81076dc4ffdb426e2eee03a93',
        'active': True,
    }

    def test_the_live_shape_parses(self):
        """Field names as read from api.darkbloom.dev/v1/releases/latest on Sep 30 (0.9.12)."""
        release = di.parse_release(self.good)
        self.assertEqual(release['version'], '0.9.12')
        self.assertEqual(release['bundleHash'], self.good['bundle_hash'])

    def test_a_missing_field_is_refused(self):
        for field in ('url', 'bundle_hash', 'binary_hash', 'metallib_hash', 'version'):
            data = dict(self.good)
            del data[field]
            with self.assertRaises(di.InstallFailed) as caught:
                di.parse_release(data)
            self.assertEqual(caught.exception.code, 'release')
            self.assertIn(field, caught.exception.detail)
            data[field] = ''
            with self.assertRaises(di.InstallFailed):
                di.parse_release(data)

    def test_an_http_url_is_refused(self):
        for url in (
            'http://pub-test.r2.dev/x.tar.gz',
            'ftp://x/y',
            'https://user@evil.example/x',
            'https:///nohost',
            'https://x/y z',
            'file:///etc/passwd',
        ):
            with self.assertRaises(di.InstallFailed, msg=url):
                di.parse_release({**self.good, 'url': url})

    def test_hashes_version_and_platform_are_checked(self):
        for change in (
            {'bundle_hash': 'abc'},
            {'binary_hash': 'z' * 64},
            {'metallib_hash': 1},
            {'version': '../../x'},
            {'platform': 'linux-x64'},
            {'active': False},
        ):
            with self.assertRaises(di.InstallFailed, msg=change):
                di.parse_release({**self.good, **change})

    def test_redirects_stay_on_https(self):
        handler = di.HttpsOnlyRedirect()
        request = urllib.request.Request('https://api.darkbloom.dev/v1/releases/latest')
        with self.assertRaises(urllib.error.HTTPError):
            handler.redirect_request(request, None, 302, 'Found', {}, 'http://api.darkbloom.dev/x')
        moved = handler.redirect_request(request, None, 302, 'Found', {}, 'https://cdn.example/x')
        self.assertEqual(moved.full_url, 'https://cdn.example/x')

    def test_the_real_opener_never_opens_http(self):
        with self.assertRaises(di.InstallFailed):
            di.open_url('http://api.darkbloom.dev/v1/releases/latest')

    def test_a_response_that_ended_off_https_is_refused(self):
        opener = FakeOpener(self.good)
        opener.redirects[di.RELEASE_URL] = 'http://api.darkbloom.dev/v1/releases/latest'
        with self.assertRaises(di.InstallFailed) as caught:
            di.fetch_release(opener)
        self.assertEqual(caught.exception.code, 'release')

    def test_there_is_no_way_to_skip_a_check(self):
        """No check is skippable, not even by a flag (§3): the install takes no options."""
        self.assertEqual(
            list(inspect.signature(di.install).parameters),
            ['home', 'runner', 'consented', 'opener', 'progress', 'cancel'],
        )
        source = inspect.getsource(di)
        for word in ('skip_', 'insecure', 'no_verify', 'SKIP', 'BLOOM_SKIP'):
            self.assertNotIn(word, source)


class InstallTests(Base):
    def test_a_verified_install_puts_darkbloom_in_place(self):
        data, release = self.bundle()
        phases = []
        result = self.install(data, release, progress=lambda phase, *a: phases.append(phase))
        self.assertEqual(result['version'], '0.9.12')
        self.assertTrue(result['enclave'])
        app = self.home / '.darkbloom/Darkbloom.app'
        self.assertTrue(app.is_dir())
        for name in ('darkbloom', 'darkbloom-enclave', 'mlx.metallib'):
            link = self.home / '.darkbloom/bin' / name
            self.assertTrue(link.is_symlink())
            # As install.sh links them: relative, into the app's Contents/MacOS.
            self.assertEqual(os.readlink(link), '../Darkbloom.app/Contents/MacOS/' + name)
            self.assertEqual(link.resolve(), (app / 'Contents/MacOS' / name).resolve())
        self.assertEqual(self.mac.smoke_env, SMOKE_ENV)  # the script's smoke environment
        self.assertEqual(self.staging(), [])
        self.assertEqual(
            [p for p in phases if p != 'download'][:1] + sorted(set(phases)),
            ['release'] + sorted({'release', 'download', 'verify', 'smoke', 'swap', 'enclave'}),
        )
        # The pinned requirement, exactly as specified; Gatekeeper; the smoke test; the key.
        signs = [c for c in self.mac.commands if c[0] == '/usr/bin/codesign']
        self.assertEqual(
            signs[0][:5],
            [
                '/usr/bin/codesign',
                '--verify',
                '--deep',
                '--strict',
                '-R=anchor apple generic and identifier "io.darkbloom.provider" and '
                'certificate leaf[subject.OU] = "SLDQ2GJ6TL"',
            ],
        )
        self.assertTrue(signs[-1][-1].endswith('/.darkbloom/Darkbloom.app'))  # again, in place
        self.assertIn(['/usr/sbin/spctl', '--assess', '--type', 'execute', '-v'], [c[:5] for c in self.mac.commands])
        whats = [w for _, w in self.mac.events]
        self.assertEqual(whats, ['smoke', 'enclave'])
        # Nothing else: no shell profile, no /usr/local/bin, no profile, no sudo.
        self.assertEqual(self.mac.unexpected, [])
        self.assertFalse(any('sudo' in c[0] for c in self.mac.commands))
        self.assertFalse((self.home / '.zshrc').exists())

    def test_the_staging_folder_is_private_and_in_darkbloom(self):
        seen = []
        real = di.make_staging

        def spy(home):
            path = real(home)
            seen.append((path, oct(os.stat(path).st_mode & 0o777)))
            return path

        data, release = self.bundle()
        with mock.patch.object(di, 'make_staging', spy):
            self.install(data, release)
        path, mode = seen[0]
        self.assertEqual(path.parent, self.home / '.darkbloom')
        self.assertRegex(path.name, r'^\.bloomgauge-staging-[0-9a-f]{32}$')
        self.assertEqual(mode, '0o700')

    def test_a_wrong_bundle_hash_is_refused(self):
        data, release = self.bundle()
        tampered = data[:-10] + bytes(10)
        self.refused('hash', tampered, release)

    def test_a_download_changed_on_disk_after_hashing_is_refused(self):
        data, release = self.bundle()
        real = di.sha256_file

        def tamper(path):
            if str(path).endswith('bundle.tar.gz'):
                with open(path, 'ab') as handle:
                    handle.write(b'x')
            return real(path)

        with mock.patch.object(di, 'sha256_file', tamper):
            self.refused('hash', data, release)

    def test_a_short_download_is_refused(self):
        data, release = self.bundle()
        opener = FakeOpener(release, data)

        class Short(di.InstallFailed):
            pass

        original = opener.__call__

        def short(url, timeout=None):
            response = original(url, timeout)
            if url == release['url']:
                response.headers = {'Content-Length': str(len(data) + 5)}
            return response

        self.refused('download', data, release, opener=short)

    def test_wrong_binary_or_metallib_hashes_are_refused_flat_and_in_the_app(self):
        cases = [
            ('binary-hash', {'flat': {'darkbloom': b'other binary'}}),
            ('metallib-hash', {'flat': {'mlx.metallib': b'other metallib'}}),
        ]
        for code, kwargs in cases:
            data, release = self.bundle(**kwargs)
            self.refused(code, data, release)
        # Inside the app: the flat copy matches the release, the app's own copy doesn't.
        import hashlib

        flat = b'\xcf\xfa\xed\xfe flat darkbloom engine_v2_kv_backend'
        data, release = self.bundle(flat={'darkbloom': flat})
        release['binary_hash'] = hashlib.sha256(flat).hexdigest()
        self.refused('binary-hash', data, release)
        flat = b'flat metallib'
        data, release = self.bundle(flat={'mlx.metallib': flat})
        release['metallib_hash'] = hashlib.sha256(flat).hexdigest()
        self.refused('metallib-hash', data, release)

    def test_every_file_install_sh_requires(self):
        for kwargs in (
            {'flat': {'darkbloom': None}},
            {'flat': {'darkbloom-enclave': None}},
            {'flat': {'mlx.metallib': None}},
            {'in_app': ('darkbloom', 'mlx.metallib')},  # no darkbloom-enclave in the app
            {'in_app': ('darkbloom', 'darkbloom-enclave')},  # no mlx.metallib in the app
        ):
            with self.subTest(kwargs=kwargs):
                data, release = self.bundle(**kwargs)
                self.refused('layout', data, release)

    def test_a_flat_only_bundle_is_refused(self):
        import hashlib
        import io
        import tarfile

        buffer = io.BytesIO()
        with tarfile.open(fileobj=buffer, mode='w:gz') as tar:
            for name, body in (('bin/darkbloom', b'b'), ('bin/darkbloom-enclave', b'e'), ('bin/mlx.metallib', b'm')):
                info = tarfile.TarInfo(name)
                info.size = len(body)
                tar.addfile(info, io.BytesIO(body))
        data = buffer.getvalue()
        _, release = self.bundle()
        release.update(
            bundle_hash=hashlib.sha256(data).hexdigest(),
            binary_hash=hashlib.sha256(b'b').hexdigest(),
            metallib_hash=hashlib.sha256(b'm').hexdigest(),
        )
        self.refused('layout', data, release)

    def test_a_pre_paged_release_is_refused(self):
        for kwargs in (
            {'paged': None},  # no paged-kernel-v1
            {'paged': '0'},
            {'paged': '1\n1'},
            {'binary': b'\xcf\xfa\xed\xfe darkbloom 0.9.7'},  # no engine_v2_kv_backend
            {'metal': 0},
            {'metal': 2},  # exactly one
            {'metal_bytes': b''},  # and not empty
        ):
            with self.subTest(kwargs=kwargs):
                data, release = self.bundle(**kwargs)
                self.refused('layout', data, release)

    def test_the_paged_marker_may_end_with_a_newline(self):
        data, release = self.bundle(paged='1\n')
        self.install(data, release)

    def test_a_wrong_team_or_identifier_is_refused(self):
        for signature in ({'team': 'ABCDE12345'}, {'identifier': 'io.example.provider'}, {'anchor': 'adhoc'}):
            data, release = self.bundle(**signature)
            error = self.refused('signature', data, release)
            self.assertIn('SLDQ2GJ6TL', error.detail)
            self.assertNotIn('smoke', [w for _, w in self.mac.events])  # never ran it

    def test_a_fan_helper_must_carry_its_own_pin(self):
        data, release = self.bundle(fan_helper='io.darkbloom.fan-helper')
        self.install(data, release)
        helper = [c for c in self.mac.commands if c[0] == '/usr/bin/codesign' and 'fan-helper' in c[-1]]
        self.assertTrue(helper[0][-1].endswith('Darkbloom.app/Contents/Helpers/darkbloom-fan-helper'))
        self.assertIn('identifier "io.darkbloom.fan-helper"', helper[0][4])
        shutil.rmtree(self.home / '.darkbloom')
        data, release = self.bundle(fan_helper='io.example.fan')
        self.refused('fan-helper', data, release)

    def test_the_fan_helper_set_is_all_there_or_all_absent(self):
        for parts in (('helper',), ('capability',), ('code',), ('helper', 'capability'), ('helper', 'code'), ('capability', 'code')):
            with self.subTest(parts=parts):
                data, release = self.bundle(fan_helper='io.darkbloom.fan-helper', fan_parts=parts)
                self.refused('fan-helper', data, release)
        data, release = self.bundle(fan_helper='io.darkbloom.fan-helper', fan_mode=0o700)
        self.refused('fan-helper', data, release)

    def test_the_app_attest_callback_must_pass_its_smoke_test(self):
        data, release = self.bundle(attest=True, attest_line=False)
        self.refused('smoke', data, release)
        data, release = self.bundle(attest=True)
        self.install(data, release)

    def test_gatekeeper_must_accept_it_as_notarized(self):
        data, release = self.bundle(notarized=False)
        self.refused('gatekeeper', data, release)
        data, release = self.bundle()
        self.mac.gatekeeper_off = True  # "accepted" with an override proves nothing
        self.refused('gatekeeper', data, release)

    def test_a_smoke_failure_is_refused(self):
        data, release = self.bundle(smoke=1)
        self.refused('smoke', data, release)

    def test_unsafe_archives_are_refused_before_extraction(self):
        def reg(info):
            info.size = 1

        def link_to(target):
            def tweak(info):
                info.type = tarfile.SYMTYPE
                info.linkname = target

            return tweak

        def hard(info):
            info.type = tarfile.LNKTYPE
            info.linkname = 'bin/darkbloom'

        def setuid(info):
            info.size = 1
            info.mode = 0o4755

        def device(info):
            info.type = tarfile.CHRTYPE

        for members in (
            [('../escape', reg)],
            [('/etc/evil', reg)],
            [('Darkbloom.app/Contents/../../../x', reg)],
            [('Darkbloom.app/link', link_to('/etc/passwd'))],
            [('Darkbloom.app/link', link_to('../../outside'))],
            [('bin/hard', hard)],
            [('bin/tool', setuid)],
            [('dev', device)],
        ):
            data, release = self.bundle(members=members)
            self.refused('archive', data, release)
            self.assertEqual(
                [c for c in self.mac.commands if c[0] == '/usr/bin/tar'], []
            )  # never extracted
        self.assertFalse((self.home.parent / 'escape').exists())

    def test_the_bundle_root_dot_entry_is_fine(self):
        # Sep 30/Oct 1: Darkbloom's real tarballs (`tar -C dir .`) start with a "." directory
        # entry; refusing it sent every real install to the Terminal fallback.
        def directory(info):
            info.type = tarfile.DIRTYPE
            info.mode = 0o755

        data, release = self.bundle(members=[('.', directory)])
        self.install(data, release)
        for root in ('.', './'):
            info = tarfile.TarInfo(root)
            info.type = tarfile.DIRTYPE
            self.assertIsNone(di.member_problem(info))

    def test_a_dot_that_is_not_the_root_directory_is_still_refused(self):
        def reg(info):
            info.size = 1

        def link(info):
            info.type = tarfile.SYMTYPE
            info.linkname = 'bin/darkbloom'

        for name, tweak in (('.', reg), ('.', link), ('./', reg), ('bin/./darkbloom', reg), ('bin/.', reg)):
            info = tarfile.TarInfo(name)
            tweak(info)
            with self.subTest(name=name, type=info.type):
                self.assertEqual(di.member_problem(info), 'name')

    def test_a_link_inside_the_bundle_is_fine(self):
        def inside(info):
            info.type = tarfile.SYMTYPE
            info.linkname = 'MacOS/darkbloom'

        data, release = self.bundle(members=[('Darkbloom.app/Contents/Current', inside)])
        self.install(data, release)

    def test_a_newer_release_than_the_one_agreed_to_needs_a_new_agreement(self):
        data, release = self.bundle()
        error = self.refused('new-release', data, release, consented='0' * 64)
        self.assertIn('0.9.12', error.detail)
        self.assertEqual(self.mac.commands, [])  # nothing downloaded or run

    def test_an_installed_darkbloom_is_left_alone(self):
        mac = SetupDarkbloom('running')
        self.addCleanup(mac.close)
        data, release = make_bundle(mac.home.parent / 'src')
        before = mac.tree()
        with self.assertRaises(di.InstallFailed) as caught:
            di.install(mac.home, mac.run, release['bundle_hash'], FakeOpener(release, data))
        self.assertEqual(caught.exception.code, 'changed')
        self.assertEqual(mac.tree(), before)

    def test_cancel_stops_before_anything_is_installed(self):
        data, release = self.bundle()
        cancel = threading.Event()
        cancel.set()
        self.refused('cancelled', data, release, cancel=cancel)

    def test_an_enclave_failure_is_reported_not_hidden(self):
        data, release = self.bundle()
        self.mac.enclave_rc = 1
        result = self.install(data, release)
        self.assertFalse(result['enclave'])

    def test_a_failed_in_place_check_takes_the_install_back(self):
        data, release = self.bundle()
        self.mac.fail_codesign_for.add(os.path.realpath(self.home / '.darkbloom') + '/Darkbloom.app')
        self.refused('signature', data, release)
        self.assertFalse(os.path.lexists(self.home / '.darkbloom/bin'))  # made by it, taken back

    def test_leftover_dangling_links_are_replaced_and_restored_on_failure(self):
        base = self.home / '.darkbloom'
        (base / 'bin').mkdir(parents=True)
        os.symlink(str(base / 'Darkbloom.app/Contents/MacOS/darkbloom'), str(base / 'bin/darkbloom'))
        data, release = self.bundle(smoke=1)
        self.refused('smoke', data, release)
        self.assertTrue((base / 'bin/darkbloom').is_symlink())  # untouched: failed before the swap
        data, release = self.bundle()
        self.install(data, release)
        self.assertTrue((base / 'bin/darkbloom').resolve().is_file())


class SwapTests(Base):
    """Step 8: the atomic swap and its backup restore."""

    def prepare(self, existing=True, dangling=True):
        base = self.home / '.darkbloom'
        staging = di.make_staging(self.home)
        staged = staging / 'x/Darkbloom.app'
        fake_app(staged, binary=b'\xcf\xfa\xed\xfe new')
        if existing:
            fake_app(base / 'Darkbloom.app', binary=b'\xcf\xfa\xed\xfe old')
        if dangling:
            (base / 'bin').mkdir(exist_ok=True)
            os.symlink(str(base / 'Darkbloom.app/Contents/MacOS/gone'), str(base / 'bin/darkbloom'))
        return base, staging, staged, None

    def test_a_swap_that_fails_midway_restores_the_backup(self):
        base, staging, staged, targets = self.prepare()
        before = self.mac.tree()
        real = os.rename
        calls = []

        def flaky(src, dst):
            calls.append((src, dst))
            if str(dst).endswith('/bin/darkbloom-enclave'):
                raise OSError(5, 'Input/output error')
            return real(src, dst)

        with mock.patch.object(di.os, 'rename', flaky):
            with self.assertRaises(di.InstallFailed) as caught:
                di.swap(self.home, staged, staging / 'backup', allow_replace=True)
        self.assertEqual(caught.exception.code, 'swap')
        self.assertEqual(
            (base / 'Darkbloom.app/Contents/MacOS/darkbloom').read_bytes(), b'\xcf\xfa\xed\xfe old'
        )
        self.assertTrue(staged.is_dir())  # the new app went back to staging
        self.assertEqual(os.readlink(base / 'bin/darkbloom'), str(base / 'Darkbloom.app/Contents/MacOS/gone'))
        self.assertEqual(self.mac.tree(), before)  # exactly as it was (temp links gone too)

    def test_every_failure_point_restores_everything(self):
        for fail_at in range(1, 8):
            base, staging, staged, targets = self.prepare()
            before = self.mac.tree()
            real = os.rename
            count = [0]

            def flaky(src, dst):
                count[0] += 1
                if count[0] == fail_at:
                    raise OSError(5, 'Input/output error')
                return real(src, dst)

            with mock.patch.object(di.os, 'rename', flaky):
                try:
                    di.swap(self.home, staged, staging / 'backup', allow_replace=True)
                    succeeded = True
                except di.InstallFailed:
                    succeeded = False
            if not succeeded:
                self.assertEqual(self.mac.tree(), before, 'failure at rename %d' % fail_at)
            shutil.rmtree(base)

    def test_setup_never_replaces_an_existing_app(self):
        base, staging, staged, targets = self.prepare()
        before = self.mac.tree()
        with self.assertRaises(di.InstallFailed) as caught:
            di.swap(self.home, staged, staging / 'backup')
        self.assertEqual(caught.exception.code, 'changed')
        self.assertEqual(self.mac.tree(), before)

    def test_live_links_are_never_replaced(self):
        base, staging, staged, targets = self.prepare(existing=False, dangling=False)
        (base / 'bin').mkdir()
        (base / 'bin/darkbloom').write_text('#!/bin/sh\n')  # someone else's darkbloom
        before = self.mac.tree()
        with self.assertRaises(di.InstallFailed) as caught:
            di.swap(self.home, staged, staging / 'backup')
        self.assertEqual(caught.exception.code, 'changed')
        self.assertEqual(self.mac.tree(), before)


class StagingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = pathlib.Path(self.tmp.name).resolve() / 'home'
        (self.home / '.darkbloom').mkdir(parents=True)

    def test_only_old_staging_folders_are_removed(self):
        base = self.home / '.darkbloom'
        old = base / ('.bloomgauge-staging-' + 'a' * 32)
        young = base / ('.bloomgauge-staging-' + 'b' * 32)
        other = base / '.bloomgauge-staging-notours'
        keep = base / 'Darkbloom.app'
        for path in (old, young, other, keep):
            path.mkdir()
            (path / 'f').write_text('x')
        outside = self.home / 'outside'
        outside.mkdir()
        (outside / 'precious').write_text('x')
        link = base / ('.bloomgauge-staging-' + 'c' * 32)
        os.symlink(str(outside), str(link))
        past = time.time() - 2 * 86400
        for path in (old, other, keep):
            os.utime(path, (past, past))
        os.utime(str(link), (past, past), follow_symlinks=False)
        self.assertEqual(di.cleanup_staging(self.home), 1)
        self.assertFalse(old.exists())
        for path in (young, other, keep, outside / 'precious'):
            self.assertTrue(path.exists(), path)
        self.assertTrue(link.is_symlink())

    def test_a_read_only_folder_from_the_download_is_still_removed(self):
        staging = di.make_staging(self.home)
        locked = staging / 'x/Darkbloom.app/Contents'
        locked.mkdir(parents=True)
        (locked / 'f').write_text('x')
        os.chmod(locked, 0o555)
        self.assertTrue(di.remove_staging(self.home, staging))
        self.assertFalse(staging.exists())

    def test_empty_or_relative_homes_are_refused(self):
        for home in (pathlib.Path(''), pathlib.Path('relative/home'), pathlib.Path('/'), pathlib.Path('/Users')):
            self.assertFalse(di.home_ok(home), home)
            self.assertEqual(di.cleanup_staging(home), 0)
            self.assertFalse(di.remove_staging(home, pathlib.Path('/.darkbloom/.bloomgauge-staging-' + 'a' * 32)))
        with self.assertRaises(di.InstallFailed):
            di.make_staging(pathlib.Path(''))

    def test_remove_staging_refuses_anything_else(self):
        base = self.home / '.darkbloom'
        for path in (base, base / 'Darkbloom.app', self.home, base / '.bloomgauge-staging-', base / ('.bloomgauge-staging-' + 'A' * 32)):
            path.mkdir(exist_ok=True)
            self.assertFalse(di.remove_staging(self.home, path), path)
            self.assertTrue(path.exists())

    def test_child_commands_never_get_bloomgauges_secrets(self):
        with mock.patch.dict(os.environ, {'BLOOM_SESSION_TOKEN': 's', 'BLOOM_NATIVE_TOKEN': 'n', 'PATH': '/usr/bin'}):
            env = di.child_env({'DARKBLOOM_NO_UPDATE_CHECK': '1'})
        self.assertNotIn('BLOOM_SESSION_TOKEN', env)
        self.assertNotIn('BLOOM_NATIVE_TOKEN', env)
        self.assertEqual(env['DARKBLOOM_NO_UPDATE_CHECK'], '1')


@unittest.skipUnless(os.path.exists('/usr/bin/codesign') and os.path.exists('/usr/bin/true'), 'needs macOS codesign')
class RealSignatureTests(unittest.TestCase):
    """A real bundle, signed ad hoc as io.darkbloom.provider, is refused by the real codesign
    against the pinned requirement (another identity than Eigen Labs' team)."""

    def test_an_ad_hoc_signature_with_the_right_identifier_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            app = pathlib.Path(tmp) / 'Darkbloom.app'
            (app / 'Contents/MacOS').mkdir(parents=True)
            import plistlib

            (app / 'Contents/Info.plist').write_bytes(
                plistlib.dumps({'CFBundleIdentifier': 'io.darkbloom.provider', 'CFBundleExecutable': 'darkbloom'})
            )
            shutil.copy('/usr/bin/true', app / 'Contents/MacOS/darkbloom')
            signed = subprocess.run(
                ['/usr/bin/codesign', '--force', '--sign', '-', '--identifier', 'io.darkbloom.provider', str(app)],
                capture_output=True,
                text=True,
                timeout=60,
            )
            if signed.returncode != 0:
                self.skipTest('ad hoc signing unavailable: ' + signed.stderr[-200:])
            plain = subprocess.run(
                ['/usr/bin/codesign', '--verify', '--deep', '--strict', str(app)],
                capture_output=True,
                text=True,
                timeout=60,
            )
            self.assertEqual(plain.returncode, 0, plain.stderr)  # validly signed...
            self.assertIs(di.signed_by_pin(subprocess.run, app), False)  # ...but not by the pin
            with self.assertRaises(di.InstallFailed) as caught:
                di.verify_signature(subprocess.run, app)
            self.assertEqual(caught.exception.code, 'signature')


if __name__ == '__main__':
    unittest.main()
