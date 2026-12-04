"""The window title and About name the build running: "BloomGauge 1.58" (Andrew, Oct 9: no beta number since 58)."""

from swift_harness import compile_swift
from pathlib import Path
import shutil, subprocess, unittest

SOURCE = Path(__file__).with_name('App.swift').read_text()


@unittest.skipUnless(shutil.which('swiftc'), 'Swift compiler required')
class WindowTitlePolicyTests(unittest.TestCase):
    def test_name_beta_and_running_version(self):
        policy = SOURCE.split('// BEGIN window title policy')[1].split('// END window title policy.')[0]
        policy = policy[policy.index('\n') :]
        harness = """
// Since 58 (Andrew, Oct 9): "BloomGauge 1.58", never a beta number; a hotfix shows its patch.
precondition(bloomWindowTitle(name:"BloomGauge Beta",version:"1.58.0",beta:58) == "BloomGauge 1.58")
precondition(bloomWindowTitle(name:"BloomGauge",version:"1.58.0") == "BloomGauge 1.58")
precondition(bloomWindowTitle(name:"BloomGauge",version:"1.58.1") == "BloomGauge 1.58.1")
precondition(bloomWindowTitle(name:"BloomGauge Beta",version:"1.36.64",beta:45) == "BloomGauge 1.36.64")
precondition(bloomWindowTitle(name:"BloomGauge",version:"1.60.10") == "BloomGauge 1.60.10")
// No release version (a run from source, a damaged Info.plist): the name alone.
for version in [nil, "", "development", "1.36", "1.36.65 ", "1.36.65\\n", "1.36.65\\nX", "v1.36.65"] as [String?] {
    precondition(bloomWindowTitle(name:"BloomGauge Beta",version:version,beta:45) == "BloomGauge")
}
precondition(bloomWindowTitle(name:nil,version:"1.36.65") == "BloomGauge 1.36.65")
precondition(bloomWindowTitle(name:"",version:nil) == "BloomGauge")

// The beta number comes from the bundled notes for this version, on beta builds only.
func notes(_ id:String,_ version:String="1.36.64")->Data {
    try! JSONSerialization.data(withJSONObject:["id":id,"version":version,"title":"t","highlights":[]])
}
precondition(bloomBetaNumber(notes:notes("bloom-1.36.64-beta45"),version:"1.36.64",channel:"beta") == 45)
precondition(bloomBetaNumber(notes:notes("beta23"),version:"1.36.64",channel:"beta") == 23)
for channel in ["local", "personal", "", nil] as [String?] {
    precondition(bloomBetaNumber(notes:notes("bloom-1.36.64-beta45"),version:"1.36.64",channel:channel) == nil)
}
precondition(bloomBetaNumber(notes:notes("bloom-1.36.63-beta44","1.36.63"),version:"1.36.64",channel:"beta") == nil)
precondition(bloomBetaNumber(notes:nil,version:"1.36.64",channel:"beta") == nil)
precondition(bloomBetaNumber(notes:notes("bloom-1.36.64-beta45"),version:nil,channel:"beta") == nil)
precondition(bloomBetaNumber(notes:Data("not json".utf8),version:"1.36.64",channel:"beta") == nil)
precondition(bloomBetaNumber(notes:Data(repeating:32,count:32769),version:"1.36.64",channel:"beta") == nil)
for id in ["bloom-1.36.64", "bloom-1.36.64-beta045", "bloom-1.36.64-beta45x", "bloom-1.36.64-beta12345", "bloom-1.36.64-alphabeta2"] {
    precondition(bloomBetaNumber(notes:notes(id),version:"1.36.64",channel:"beta") == nil)
}

// About BloomGauge: the usual version and build on every build since 58.
precondition(bloomAboutVersion(version:"1.58.0",beta:58) == ("1.58.0",nil))
precondition(bloomAboutVersion(version:"1.36.64",beta:nil) == ("1.36.64",nil))
print("Window title policy passed")
"""
        exe = compile_swift('import Foundation\n' + policy + harness)
        result = subprocess.run([str(exe)], capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('Window title policy passed', result.stdout)


class WindowTitleSourceTests(unittest.TestCase):
    def test_title_and_about_use_the_bundle_name_version_and_beta(self):
        for line in (
            'window.title=bloomWindowTitle(name:Bundle.main.object(forInfoDictionaryKey:"CFBundleDisplayName") as? String,',
            'version:Bundle.main.object(forInfoDictionaryKey:"CFBundleShortVersionString") as? String,',
            'beta:betaNumber)',
            'notes:Bundle.main.url(forResource:"release-notes",withExtension:"json")',
            'channel:Bundle.main.object(forInfoDictionaryKey:"BloomReleaseChannel") as? String)',
            'let shown=bloomAboutVersion(',
            '.applicationVersion:shown.application',
            'if let build=shown.build{options[.version]=build}',
        ):
            self.assertIn(line, SOURCE)

    def test_the_notes_it_reads_are_bundled(self):
        bundled = Path(__file__).with_name('bundle-resources.txt').read_text().split()
        self.assertIn('release-notes.json', bundled)


if __name__ == '__main__':
    unittest.main()
