// 1.63 (Andrew, Oct 18): three root tabs in Simple and Full, a home that answers "is my Mac OK",
// and Simple or Full as a choice (tour step, Settings, and a link at the foot of the home).
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';

const read = (file) => readFileSync(new URL(file, import.meta.url), 'utf8');
const nav = read('../components/dashboard/app-navigation.tsx');
const page = read('../app/page.tsx');
const tour = read('../components/dashboard/tour.tsx');
const settings = read('../components/dashboard/settings-screen.tsx');
const glance = read('../components/dashboard/home-glance.tsx');
const { simpleHiddenScreens, viewText } = await import('./view-mode.ts');

test('three root tabs, then More: Earnings, Control, Analysis', () => {
  const ids = [...nav.matchAll(/^ {4}id: '([a-z]+)',$/gm)].map((m) => m[1]);
  assert.deepEqual(ids, ['earnings', 'models', 'analysis', 'more']);
  assert.doesNotMatch(nav, /id: 'machines'/);
  assert.match(
    nav,
    /\['overview', 'Overview'\],\s*\['charts', 'Earnings detail'\],\s*\['machines', 'All Macs'\],/,
  );
});

test('Simple hides the rarely used pages from the strip, never the one on screen', () => {
  assert.deepEqual(
    [...simpleHiddenScreens].sort(),
    ['activity', 'machines', 'rule'],
  );
  assert.match(nav, /pagesForMode\(/);
  assert.match(nav, /primaryPages\(screen, useViewMode\(\)\)/);
});

test('the home: the glance first, the cards below it in Full only', () => {
  const overview = page.slice(page.indexOf('<AppScreen name="overview">'));
  const glanceAt = overview.indexOf('<HomeGlance');
  const layoutAt = overview.indexOf('<EarningsLayout');
  assert.ok(glanceAt > 0 && glanceAt < layoutAt);
  assert.match(overview.slice(glanceAt, layoutAt), /viewMode === 'full' && \(/);
  // 1.62 polish: no "My Macs ↗" on the device strip; the tab strip already leads home.
  assert.doesNotMatch(page, /My Macs ↗/);
});

test('the glance links to Control and, in Simple, the way to Full (Earnings detail is the sub-tab right above)', () => {
  assert.match(glance, /navigate\('now'\)/);
  assert.doesNotMatch(glance, /navigate\('charts'\)/);
  assert.match(glance, /mode === 'simple' && \(/);
  assert.match(glance, /setViewMode\('full'\)/);
  assert.equal(viewText.switchToFull, 'Switch to Full');
});

test('the tour step explains both views, saves Simple for a new Mac, and keeps Skip and Start', () => {
  assert.match(tour, /useEffect\(\(\) => startOnSimple\(\), \[\]\)/);
  assert.match(tour, /type="radio"/);
  assert.match(viewText.simpleBody, /What most people check/);
  assert.match(viewText.fullBody, /Everything/);
  assert.match(viewText.change, /More → Settings → View/);
});

test('Settings has the View row first, and the layout row only where the cards are', () => {
  // Redesign pass 2: View and Appearance lead the General card. Andrew keeps the layout editor
  // for 1.62, so "My Macs layout" stays: a kit row, on the Full view only.
  assert.match(
    settings,
    /<StdRows>\s*<ViewSetting \/>\s*<AppearanceSetting \/>/,
  );
  assert.match(settings, /mode === 'full' && \(\s*<ActionRow\s+id="layout"/);
  assert.match(settings, /requestLayoutEdit\(\);\s*navigate\('overview'\);/);
});

test('Earnings detail: one segmented control, Chart · Days · Credits, and no tiles (redesign pass 2)', () => {
  const charts = page.slice(
    page.indexOf('<AppScreen name="charts">'),
    page.indexOf('</AppScreen>', page.indexOf('<AppScreen name="charts">')),
  );
  // Balance and Withdraw are on the home's Totals; Jobs completed went.
  assert.doesNotMatch(charts, /glance-tile|Jobs completed|className="eyebrow"/);
  assert.doesNotMatch(page, /Average per job/);
  assert.doesNotMatch(page, /e\.lifetime \/ e\.count/);
  assert.match(
    charts,
    /id="credits"\s+className="app-result-toggle charts-view-toggle"/,
  );
  assert.deepEqual(
    [
      ...charts.matchAll(
        /onClick=\{\(\) => setChartsView\('(\w+)'\)\}\s*>\s*(\w+)\s*</g,
      ),
    ].map((m) => `${m[1]}:${m[2]}`),
    ['charts:Chart', 'days:Days', 'list:Credits'],
  );
  // Each view is one panel: the chart, the earning-days calendar, the credit list.
  assert.match(charts, /chartsView === 'list' \? \(\s*<CreditsPanel/);
  assert.match(charts, /chartsView === 'days' \? \(\s*<DailyEarningsPanel/);
  assert.match(charts, /\) : \(\s*<EarningsPanel/);
  // A link to #credits (the old Credits screen) still opens the list.
  assert.match(page, /if \(creditsAsked\) setChartsView\('list'\);/);
});
