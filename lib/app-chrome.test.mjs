// The header and tab bars stay in reach while a page scrolls, and each tab keeps its place
// (user request, Oct 2). Phones already had a sticky header and tab strip; wider windows
// keep the header and both tab bars together in one sticky block.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';

const read = (file) =>
  readFileSync(new URL('../' + file, import.meta.url), 'utf8');
const css = read('app/globals.css');
const rule = (selector, from = css) => {
  const at = from.indexOf(`${selector} {`);
  assert.notEqual(at, -1, `${selector} has no rule`);
  return from.slice(at, from.indexOf('}', at));
};

test('the header and both tab bars sit in one block', () => {
  assert.match(
    read('app/page.tsx'),
    /<div className="app-chrome">\s*<header className="topbar">[\s\S]*?<\/header>\s*<DesktopNavigation \/>\s*<MobileNavigation \/>\s*<\/div>/,
  );
});

test('wide windows keep the block on top; phones and short windows are unchanged', () => {
  // Outside the wide-window rule the block adds no box: the phone's own sticky header and
  // tab strip work as before.
  assert.match(rule('.app-chrome'), /display: contents;/);
  const query = '@media (min-width: 681px) and (min-height: 600px) {';
  const wide = css.slice(css.indexOf(query));
  assert.notEqual(css.indexOf(query), -1);
  const block = rule('.app-chrome', wide);
  assert.match(block, /position: sticky;/);
  assert.match(block, /top: 0;/);
  // Opaque in both themes: cards scroll under it, not through it.
  assert.match(block, /background: var\(--background\);/);
  // Above the cards, below menus (110), the report prompt (115) and sheets (120).
  const z = Number(block.match(/z-index: (\d+);/)?.[1]);
  assert.ok(z > 2 && z < 110, `z-index ${z}`);
  // "Scroll to this card" stops below the bars.
  assert.match(
    rule('html', wide),
    /scroll-padding-top: calc\(var\(--app-chrome-height, 0px\) \+ \d+px\);/,
  );
});

test('the block height is measured on wide windows as well as phones', () => {
  const navigation = read('components/dashboard/app-navigation.tsx');
  assert.match(navigation, /closest<HTMLElement>\('\.app-chrome'\)/);
  assert.match(navigation, /if \(!mobile\) observer\.observe\(chrome!\);/);
});

test('each screen keeps its own scroll position', () => {
  const navigation = read('components/dashboard/app-navigation.tsx');
  // Saved on leaving, restored on return, and each section returns to its last sub-tab.
  assert.match(navigation, /positions\.current\[screen\] = readScroll\(\);/);
  assert.match(
    navigation,
    /pendingScroll\.current = target\.section\s*\? 0\s*: \(positions\.current\[next\] \?\? 0\);/,
  );
  assert.match(
    navigation,
    /lastPages\.current\[section\.id\] \?\? section\.pages\[0\]\[0\]/,
  );
});
