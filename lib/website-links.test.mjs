import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import ts from 'typescript';
const read = (file) =>
  readFileSync(new URL('../' + file, import.meta.url), 'utf8');
const code = ts.transpileModule(read('lib/website-links.ts'), {
  compilerOptions: { module: ts.ModuleKind.ESNext },
}).outputText;
const { bloomWebsite, bloomWebsiteLinks, bloomGitHubRepo } = await import(
  'data:text/javascript;base64,' + Buffer.from(code).toString('base64')
);
// 1.62 polish: About's links are rows (std-rows.tsx LinkRow): a web page opens in a new tab
// with no referrer; an email link opens Mail as before.
const linkRow = () => {
  const rows = read('components/dashboard/std-rows.tsx');
  return rows.slice(rows.indexOf('export function LinkRow'));
};
const opensOutside = (row) => {
  assert.match(row, /const external = !href\.startsWith\('mailto:'\);/);
  assert.match(row, /target: '_blank'/);
  assert.match(row, /rel: 'noopener noreferrer'/);
  assert.match(row, /referrerPolicy: 'no-referrer'/);
};
test('public website shortcuts are exact URLs without private state or tracking', () => {
  assert.deepEqual(Object.values(bloomWebsite), [
    'https://bloomgauge.io/',
    'https://bloomgauge.io/changelog',
    'https://bloomgauge.io/guide',
    'https://bloomgauge.io/support',
    'https://bloomgauge.io/privacy',
  ]);
  // Beta 56 (About): the in-app Guide replaced the setup guide's link; the privacy notice joined.
  assert.deepEqual(
    bloomWebsiteLinks.map((link) => link.label),
    [
      'BloomGauge website',
      'What’s new in every version',
      'Privacy notice',
      'Support website',
    ],
  );
  for (const link of bloomWebsiteLinks) {
    const url = new URL(link.href);
    assert.equal(url.origin, 'https://bloomgauge.io');
    assert.equal(url.search, '');
    assert.equal(url.hash, '');
    assert.equal(url.username, '');
    assert.equal(url.password, '');
  }
});
test('both shared navigation surfaces expose the links; changelog is available from bundled notes', () => {
  // Beta 56: once, in More › Help › About; the hub lists screens only.
  assert.match(
    read('components/dashboard/about-bloom.tsx'),
    /<WebsiteLinks\s*\/>/,
  );
  assert.doesNotMatch(
    read('components/dashboard/app-navigation.tsx'),
    /WebsiteLinks/,
  );
  const links = read('components/dashboard/website-links.tsx');
  assert.match(
    links,
    /<LinkRow key=\{link\.href\} label=\{link\.label\} href=\{link\.href\} \/>/,
  );
  assert.match(
    links,
    /<LinkRow label="Email support" href=\{supportEmail\} \/>/,
  );
  opensOutside(linkRow());
  assert.doesNotMatch(
    links,
    /fetch\(|window\.|localStorage|postMessage|onClick/,
  );
  assert.match(
    read('components/dashboard/release-notes.tsx'),
    /href=\{bloomWebsite.changelog\}/,
  );
  const native = read('native/App.swift');
  assert.match(
    native,
    /navigationAction.navigationType == \.linkActivated && navigationAction.sourceFrame.isMainFrame && isBloomHelpLink/,
  );
});
test('About has a permanent Star on GitHub link to exactly the repository page', () => {
  assert.equal(bloomGitHubRepo, 'https://github.com/andrew-serrao/bloomgauge');
  const about = read('components/dashboard/about-bloom.tsx');
  assert.match(
    about,
    /<LinkRow\s+label="Star on GitHub"\s+line="A star helps other Darkbloom providers find BloomGauge\."\s+href=\{bloomGitHubRepo\}/,
  );
  opensOutside(linkRow());
  // The Mac window opens exactly this page in the default browser, nothing else on GitHub.
  const policy = read('native/App.swift')
    .split('// BEGIN help link policy')[1]
    .split('// END help link policy.')[0];
  assert.match(
    policy,
    /url\.absoluteString == "https:\/\/github\.com\/andrew-serrao\/bloomgauge" \{return true\}/,
  );
  assert.equal(policy.match(/github/g).length, 1);
});
