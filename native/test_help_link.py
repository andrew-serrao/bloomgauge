"""Exercise the native external-link boundary with contact and hostile URLs."""

from swift_harness import compile_swift
from pathlib import Path
import shutil, subprocess, tempfile, unittest


@unittest.skipUnless(shutil.which('swiftc'), 'Swift compiler required')
class HelpLinkTests(unittest.TestCase):
    def test_exact_contact_routes_without_query_or_credentials(self):
        source = Path(__file__).with_name('App.swift').read_text()
        policy = source.split('// BEGIN help link policy')[1].split('// END help link policy.')[0]
        policy = policy[policy.index('\n') :]
        harness = """
let accepted = ["https://bloomgauge.io/support", "https://bloomgauge.io/#release", "https://bloomformac.com/support", "https://bloomformac.com/privacy", "https://bloomformac.com/#release", "https://darkbloom.slack.com/archives/C0C4HC8HZLN", "mailto:support@bloomgauge.io", "https://bloomgauge.io/privacy", "https://bloomgauge.io/privacy#feature-counts", "https://bloomformac.com/privacy#feature-counts", "https://darkbloom.dev/terms.html", "https://console.darkbloom.dev/link", "https://api.darkbloom.dev/link", "https://github.com/andrew-serrao/bloomgauge", "https://darkbloom.benbuschmann.com/", "https://join.slack.com/t/darkbloom/shared_invite/zt-4avxpng6o-mGa2s6mbWwvVcwzQegMOCQ"]
// Darkbloom's invite only: no other workspace, invite or Slack page.
for text in ["https://join.slack.com/t/darkbloom/shared_invite/zt-other", "https://join.slack.com/t/evil/shared_invite/zt-4avxpng6o-mGa2s6mbWwvVcwzQegMOCQ", "https://join.slack.com/t/darkbloom/shared_invite/zt-4avxpng6o-mGa2s6mbWwvVcwzQegMOCQ?x=1", "https://join.slack.com/t/darkbloom/shared_invite/zt-4avxpng6o-mGa2s6mbWwvVcwzQegMOCQ#x", "http://join.slack.com/t/darkbloom/shared_invite/zt-4avxpng6o-mGa2s6mbWwvVcwzQegMOCQ", "https://join.slack.com.evil.test/t/darkbloom/shared_invite/zt-4avxpng6o-mGa2s6mbWwvVcwzQegMOCQ", "https://user@join.slack.com/t/darkbloom/shared_invite/zt-4avxpng6o-mGa2s6mbWwvVcwzQegMOCQ", "https://join.slack.com/"] { precondition(!isBloomHelpLink(URL(string:text)!), text) }
// The repository page only: no other GitHub page, account, repository or variant.
for text in ["https://github.com/andrew-serrao/bloomgauge/", "https://github.com/andrew-serrao/bloomgauge/issues", "https://github.com/andrew-serrao/bloomgauge/releases/download/x.dmg", "https://github.com/andrew-serrao", "https://github.com/andrew-serrao/bloomgauge-evil", "https://github.com/andrew-serrao/another-repo", "https://github.com/", "https://github.com/andrew-serrao/bloomgauge?tab=readme", "https://github.com/andrew-serrao/bloomgauge#readme", "http://github.com/andrew-serrao/bloomgauge", "https://github.com:444/andrew-serrao/bloomgauge", "https://user@github.com/andrew-serrao/bloomgauge", "https://github.com.evil.test/andrew-serrao/bloomgauge", "https://evil.test/github.com/andrew-serrao/bloomgauge", "https://gist.github.com/andrew-serrao/bloomgauge", "https://GITHUB.com/andrew-serrao/bloomgauge", "https://github.com/andrew-serrao/bloomgauge/../evil"] {
    precondition(!isBloomHelpLink(URL(string:text)!), text)
}
// Ben Buschmann's Darkbloom model scores (credited in Analysis, 1.62): that one page only.
for text in ["https://darkbloom.benbuschmann.com", "https://darkbloom.benbuschmann.com/x", "https://darkbloom.benbuschmann.com/?x=1", "https://darkbloom.benbuschmann.com/#x", "http://darkbloom.benbuschmann.com/", "https://darkbloom.benbuschmann.com:444/", "https://user@darkbloom.benbuschmann.com/", "https://darkbloom.benbuschmann.com.evil.test/", "https://evil.test/darkbloom.benbuschmann.com/", "https://benbuschmann.com/", "https://www.benbuschmann.com/", "https://DARKBLOOM.benbuschmann.com/"] {
    precondition(!isBloomHelpLink(URL(string:text)!), text)
}
for text in ["https://console.darkbloom.dev/link/", "https://console.darkbloom.dev/link?code=ABCD-1234", "https://console.darkbloom.dev/link#x", "https://console.darkbloom.dev/links", "https://console.darkbloom.dev/", "https://api.darkbloom.dev/link/extra", "https://api.darkbloom.dev/v1/device/code", "http://api.darkbloom.dev/link", "https://api.darkbloom.dev:444/link", "https://user@api.darkbloom.dev/link", "https://api.darkbloom.dev.evil.test/link", "https://evil.darkbloom.dev/link", "https://darkbloom.dev/link"] { precondition(!isBloomHelpLink(URL(string:text)!)) }
for text in ["https://darkbloom.dev", "https://darkbloom.dev/", "https://darkbloom.dev/terms.html?x=1", "https://darkbloom.dev/terms.html#top", "http://darkbloom.dev/terms.html", "https://darkbloom.dev.evil.test/terms.html", "https://user@darkbloom.dev/terms.html", "https://darkbloom.dev:444/terms.html", "https://darkbloom.dev/terms", "https://darkbloom.dev/install.sh", "https://evil.darkbloom.dev/terms.html"] { precondition(!isBloomHelpLink(URL(string:text)!)) }
for text in ["https://bloomgauge.io/privacy?x=1", "https://bloomgauge.io/privacy#token", "https://bloomgauge.io/privacy#feature-counts-x", "https://bloomgauge.io/support#feature-counts", "https://bloomgauge.io/#feature-counts", "https://bloomgauge.io/privacy?x=1#feature-counts", "http://bloomgauge.io/privacy", "https://bloomgauge.io.evil.test/privacy", "https://user@bloomgauge.io/privacy", "https://bloomgauge.io:444/privacy", "https://bloomgauge.io/privacy/extra", "https://bloomgauge.io/download"] { precondition(!isBloomHelpLink(URL(string:text)!)) }
// The website's pages: bloomgauge.io, and bloomformac.com (its old host) for older links.
for host in ["bloomgauge.io", "bloomformac.com"] {
    for path in ["", "/", "/support", "/privacy", "/changelog", "/beta/quickstart", "/guide", "/earnings"] {
        let text = "https://" + host + path
        precondition(isBloomHelpLink(URL(string:text)!), text)
        precondition(!isBloomHelpLink(URL(string:text+"?token=secret")!), text)
        precondition(!isBloomHelpLink(URL(string:text+"#private-data")!), text)
        precondition(!isBloomHelpLink(URL(string:text.replacingOccurrences(of:"https:",with:"http:"))!), text)
        precondition(!isBloomHelpLink(URL(string:text.replacingOccurrences(of:host,with:host+".evil.test"))!), text)
    }
    for path in ["/beta", "/changelog/private", "/beta/quickstart/extra", "/guide/extra", "/downloads/private.dmg", "/api/owner/support", "/api/support/v1", "/owner", "/updates/beta.xml", "/media/x.png", "/#other", "/support#release"] {
        precondition(!isBloomHelpLink(URL(string:"https://" + host + path)!), host + path)
    }
}
let rejected = ["http://bloomgauge.io/support", "https://bloomgauge.io.evil.test/support", "https://bloomgauge.io@evil.test/support", "https://user@bloomgauge.io/support", "https://bloomgauge.io:444/support", "https://www.bloomgauge.io/support", "https://evil.test/bloomgauge.io/support", "http://bloomformac.com/support", "https://bloomformac.com.evil.test/support", "https://bloomformac.com@evil.test/support", "https://user@bloomformac.com/support", "https://bloomformac.com:444/support", "https://bloomformac.com/support?token=secret", "https://bloomformac.com/support#token", "https://bloomformac.com/owner", "https://bloomformac.com/updates/beta.xml", "https://darkbloom.slack.com/team/UOTHER", "https://darkbloom.slack.com/team/UEXAMPLE01", "slack://user?user=UEXAMPLE01", "mailto:support@bloomgauge.io?body=secret", "mailto:someone@example.com", "javascript:alert(1)", "file:///tmp/support"]
for text in ["https://darkbloom.slack.com/archives/C0C4HC8HZLN/p1", "https://darkbloom.slack.com/archives/C0C4HC8HZLN?x=1", "https://darkbloom.slack.com/archives/C0OTHER"] { precondition(!isBloomHelpLink(URL(string:text)!)) }
for text in accepted { precondition(isBloomHelpLink(URL(string:text)!)) }
for text in rejected { precondition(!isBloomHelpLink(URL(string:text)!)) }
print("Exact native support routes passed")
"""
        exe = compile_swift('import Foundation\n' + policy + harness)
        result = subprocess.run([str(exe)], capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == '__main__':
    unittest.main()
