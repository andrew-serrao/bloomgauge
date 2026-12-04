import copy
import json
import pathlib
import plistlib
import tempfile
import unittest
from release_notes import snapshot


class ReleaseNotesTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = pathlib.Path(self.temp.name) / 'Contents' / 'Resources'
        self.root.mkdir(parents=True)
        self.info = self.root.parent / 'Info.plist'
        self.info.write_bytes(plistlib.dumps({'CFBundleShortVersionString': '1.36.19'}))
        self.notes = {
            'id': 'bloom-1.36.19-beta23',
            'version': '1.36.19',
            'title': 'What changed',
            'highlights': [
                {
                    'title': 'Clear controls',
                    'detail': 'Explicit On and Manual preserve the saved plan.',
                }
            ],
        }
        self.path = self.root / 'release-notes.json'
        self.path.write_text(json.dumps(self.notes))

    def test_only_exact_installed_version_exposes_bundled_notes(self):
        self.assertEqual(
            snapshot(self.root), {'installedVersion': '1.36.19', 'release': self.notes}
        )
        self.info.write_bytes(plistlib.dumps({'CFBundleShortVersionString': '1.33.8'}))
        self.assertEqual(snapshot(self.root), {'installedVersion': '1.33.8', 'release': None})

    def test_the_notes_shipped_with_the_app_pass_the_reader(self):
        """A 13th highlight or one over 600 characters makes the reader drop the whole file, and
        the Mac then shows no What's new (the 1.64.1 notes hit both limits while being edited)."""
        shipped = pathlib.Path(__file__).resolve().parent / 'release-notes.json'
        notes = json.loads(shipped.read_text())
        self.path.write_bytes(shipped.read_bytes())
        self.info.write_bytes(plistlib.dumps({'CFBundleShortVersionString': notes['version']}))
        self.assertEqual(snapshot(self.root)['release'], notes)
        while len(notes['highlights']) < 13:  # one over the limit, however many ship
            notes['highlights'].append(copy.deepcopy(notes['highlights'][0]))
        self.path.write_text(json.dumps(notes))
        self.assertIsNone(snapshot(self.root)['release'])  # the limit this test guards

    def test_source_preview_missing_or_invalid_plist_never_claims_candidate_installed(self):
        self.info.unlink()
        self.assertEqual(snapshot(self.root), {'installedVersion': 'development', 'release': None})
        for value in ({'CFBundleShortVersionString': 'unknown'}, ['bad plist root']):
            self.info.write_bytes(plistlib.dumps(value))
            self.assertIsNone(snapshot(self.root)['release'])

    def test_malformed_oversize_or_markup_metadata_is_hidden(self):
        cases = ['bad JSON', '[' * 1200, ' ' * 32769]
        for text in cases:
            self.path.write_text(text)
            self.assertIsNone(snapshot(self.root)['release'])
        for change in (
            {'title': '<script>x</script>'},
            {'id': '../x'},
            {'highlights': []},
            {'highlights': [{'title': 'x', 'detail': 'x' * 601}]},
            {'extra': 'remote-url'},
        ):
            data = {**copy.deepcopy(self.notes), **change}
            self.path.write_text(json.dumps(data))
            self.assertIsNone(snapshot(self.root)['release'])

    def test_beta_builds_add_their_beta_number(self):
        # Andrew, Oct 1: show "Beta 45 (1.36.64)", not only the version.
        def channel(name, version='1.36.19'):
            info = {'CFBundleShortVersionString': version}
            if name:
                info['BloomReleaseChannel'] = name
            self.info.write_bytes(plistlib.dumps(info))
            return snapshot(self.root)

        self.assertEqual(
            channel('beta'), {'installedVersion': '1.36.19', 'release': self.notes, 'beta': 23}
        )
        # Personal and source builds share the notes but are not that beta.
        for name in ('local', None):
            self.assertNotIn('beta', channel(name))
            self.assertEqual(channel(name)['release'], self.notes)
        # Notes for another version name nothing.
        self.assertEqual(channel('beta', '1.36.20'), {'installedVersion': '1.36.20', 'release': None})
        for notes_id, beta in (
            ('beta23', 23),
            ('bloom-1.36.19-beta7', 7),
            ('bloom-1.36.19', None),
            ('bloom-1.36.19-beta023', None),
            ('bloom-1.36.19-beta23x', None),
            ('bloom-1.36.19-beta12345', None),
            ('bloom-1.36.19-alphabeta2', None),
        ):
            self.path.write_text(json.dumps({**self.notes, 'id': notes_id}))
            self.assertEqual(channel('beta').get('beta'), beta, notes_id)

    def test_missing_notes_are_a_valid_no_notice_result(self):
        self.path.unlink()
        self.assertEqual(snapshot(self.root), {'installedVersion': '1.36.19', 'release': None})


if __name__ == '__main__':
    unittest.main()
