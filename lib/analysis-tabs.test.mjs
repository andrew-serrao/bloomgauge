// 1.63: Analysis answers three questions, one sub-tab each (Andrew, Oct 19: "we should also
// included the "network" and "activity" menus that are currently hidden in "more" in the
// analysis tab"; "i like that" to the plan; then "'demand' and 'network' should be the same
// tab ... very similar to how darkbloom's console works"). Models: which pays best. Network:
// where the work is, when it comes and what each model pays. Activity: what this Mac is doing.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';

const read = (file) => readFileSync(new URL(file, import.meta.url), 'utf8');
const nav = read('../components/dashboard/app-navigation.tsx');
const page = read('../app/page.tsx');
const network = read('../components/dashboard/network-tab.tsx');
const { legacyScreen, legacyTab } = await import('./legacy-screens.ts');

/** Each pattern must match after the end of the one before it: the order of a page's blocks. */
function inOrder(source, patterns) {
  let from = 0;
  for (const pattern of patterns) {
    const hit = source.slice(from).match(pattern);
    assert.ok(hit, `${pattern} missing or out of order`);
    from += hit.index + hit[0].length;
  }
}

const screenOf = (source, name) =>
  source.slice(
    source.indexOf(`<AppScreen name="${name}">`),
    source.indexOf(
      '</AppScreen>',
      source.indexOf(`<AppScreen name="${name}">`),
    ),
  );

test('Analysis has three sub-tabs; Network and Activity left More, and the fleet left Advanced', () => {
  // 1.63 (Andrew, Oct 18): Analysis is a root tab of its own, with these pages as its strip.
  assert.match(
    nav,
    /id: 'analysis',\s*label: 'Analysis',\s*icon: ChartLine,\s*pages: \[\s*\['history', 'Models'\],\s*\['network', 'Network'\],\s*\['activity', 'Activity'\],\s*\],/,
  );
  assert.match(
    nav,
    /label: 'Control',\s*icon: SlidersHorizontal,\s*pages: \[\s*\['now', 'Now'\],\s*\['rule', '(?:Manager’s rule|Manager Switching Rules)'\],\s*\]/,
  );
  assert.doesNotMatch(page, /AnalysisNavigation/);
  const more = nav.slice(nav.indexOf("id: 'more'"), nav.indexOf('] as const;'));
  assert.doesNotMatch(more, /'activity'|'network'|'fleet'/);
  const hub = nav.slice(nav.indexOf('export function NavigationHub'));
  assert.doesNotMatch(hub, /\['activity'|\['network'|\['fleet'/);
  // Network reads the Models tab's labels and When it pays: one parent for both.
  assert.match(
    nav,
    /\['now', 'history', 'network', 'rule', 'diagnostics'\]\.includes\(screen\)\s*\?\s*'optimizer'\s*:\s*'mac';/,
  );
  assert.doesNotMatch(page, /<NetworkTab|TabsContent value="network"/);
});

test('old links open the new places', () => {
  assert.equal(legacyScreen('demand'), 'network');
  assert.equal(legacyScreen('fleet'), 'network#fleet');
  assert.equal(legacyScreen('reputation'), 'activity#reputation');
  assert.equal(legacyScreen('sessions'), 'activity#sessions');
  assert.equal(legacyTab('network'), 'network');
});

test('Network: the network now, network demand, where the work is, demand over time, when it comes, then folds', () => {
  // Redesign pass 2 (spec §4 Network): about half its phone length. Four stats in one card, then
  // every model, Demand over time with Activity by model folded at its foot, the day and the
  // week, news, then prices (folded in pass 3: an owner's pay per hour is on Models), accounts
  // and the fleet folded together.
  const screen = network.slice(network.indexOf('function NetworkScreen'));
  const order = [
    /<StdCard title="Network now" className="network-now">/,
    /<dl className="stat-row">/,
    /Macs online/,
    /Requests running/,
    /Requests · \{hoursText\(covered\)\}/,
    /Tokens · \{hoursText\(covered\)\}/,
    /<LinkRow\s+label="Darkbloom’s network page"/,
    // Andrew, Oct 20: one clear chart of demand over time by model comes before the rest.
    /<NetworkDemandPanel paused=\{paused\} \/>/,
    /<ModelsNow/,
    // Andrew, Oct 19: "demand view of requests/load per model needs to come back".
    /<ModelDemandPanel\s+capacity=\{data\?\.capacity\}\s+paused=\{paused\}\s+hosting=\{hosting\}\s+more=\{\(range\) => \(\s*<LazyFold\s+id="traffic"/,
    /<NetworkContributionsPanel paused=\{paused\} bare range=\{range\} \/>/,
    /<DemandDay model=\{model\} paused=\{paused\} \/>/,
    /<WeeklyTraffic paused=\{paused\} \/>/,
    // 1.62 polish 16-17 (Andrew): Network news, from Control › Now › More.
    /\{news\}/,
    /<FoldCard label="More about the network">/,
    /<LazyFold\s+id="price"\s+label="What each model pays"/,
    /<ModelPrices[^>]*\bbare\s*\/>/,
    /<LazyFold\s+id="top-accounts"/,
    /<TopAccounts/,
    /<LazyFold\s+id="fleet"/,
    /<h2>Where requests come from<\/h2>/,
    /<\/LazyFold>/,
  ];
  let from = 0;
  for (const pattern of order) {
    const hit = screen.slice(from).match(pattern);
    assert.ok(hit, `${pattern} missing or out of order`);
    from += hit.index + hit[0].length;
  }
  assert.match(network, /<AppScreen name="network">\s*<NetworkScreen/);
  // This Mac's rows left Network: When it pays you for Models, Is demand reaching your Mac? for
  // Activity, Demand watch for Settings and Decision details for Diagnostics.
  assert.doesNotMatch(
    network,
    /whenItPays|\{reach\}|<DemandAlertsPanel|\{decisions\}|RequestedDetails/,
  );
  // Reputation is on Activity; the one-model price chart opens from a row of What each model
  // pays, and nothing reads only the model this Mac serves.
  assert.doesNotMatch(network, /ReputationPanel|name="fleet"|priceModel/);
  assert.doesNotMatch(
    read('../components/dashboard/network-contributions.tsx'),
    /My earnings · by model/,
  );
  assert.doesNotMatch(screenOf(page, 'charts'), /<SpotPriceChart/);
});

test('Network news, Demand watch and Decision details are not on Now; Decision details are on Diagnostics', () => {
  // 1.62 polish 16-17 (Andrew: "do the polish recommendations").
  const tab = read('../components/dashboard/optimizer-tab.tsx');
  const now = screenOf(tab, 'now');
  assert.doesNotMatch(
    now,
    /<NetworkNews|<DemandAutoPanel|<DemandAlertsPanel|Decision details<\/summary>/,
  );
  // Network news keeps its phone notice and Mute for a week: pass 2 moves both to More ›
  // Settings › Notifications, where the notice's on/off is the "New models on the network"
  // row's Phone switch (native/notify_settings.py keeps it in step with the news push).
  const news = read('../components/dashboard/network-news.tsx');
  assert.match(news, /export function NetworkNewsMute\(/);
  assert.match(news, /save\(\{ action: muted \? 'unmute' : 'mute' \}\)/);
  assert.match(news, /'Mute for a week'/);
  assert.match(
    read('../components/dashboard/notification-settings.tsx'),
    /kind === 'networkNews' && <NetworkNewsMute \/>/,
  );
  // Optimizer data still feeds Network news: Network renders it as a slot.
  assert.match(
    tab,
    /news=\{\s*<NetworkNews\s+offeredNotInCatalog=\{offeredNotInCatalog\}/,
  );
  // Redesign pass 2 (spec §4): Decision details sit under the Manager's history on More ›
  // Diagnostics, closed until opened or asked for (#decision-details).
  inOrder(screenOf(tab, 'diagnostics'), [
    /<StdCard\s+title="Manager history"/,
    /<LazyFold\s+id="decision-details"\s+label="Decision details"/,
    /<DemandAutoPanel data=\{data\?\.demandAuto\} stale=\{!!error\} \/>/,
    /<StdCard title="Memory & cache"/,
    /<StdCard title="Cache cleanup"/,
  ]);
  // The home's Model comparisons still names the old row; it opens where it is now.
  const live = read('../components/dashboard/optimizer-live.tsx');
  assert.match(live, /navigation\.navigate\('network#decision-details'\)/);
  assert.equal(
    legacyScreen('network#decision-details'),
    'diagnostics#decision-details',
  );
  assert.doesNotMatch(live, /requestOptimizerDetails|navigate\('now'\)/);
});

test('Activity: Traffic with output by hour folded in, demand reaching this Mac, then four folds', () => {
  // Redesign pass 2 (spec §4 Activity): what this Mac is doing now. The rest are closed rows
  // (lazy-fold.tsx) that mount nothing until opened or asked for by a link.
  const screen = page.slice(
    page.indexOf('<AppScreen name="activity">'),
    page.indexOf('<div className="bottom-grid">'),
  );
  const order = [
    /<div className="analysis-stack">/,
    /<section id="throughput" className="screen-section">\s*<TrafficPulse/,
    /forecast=\{data\?\.forecast\}/,
    /<DemandReach/,
    /<FoldCard label="More about this Mac’s work">/,
    /<LazyFold\s+id="workload"/,
    /<WorkloadPanel/,
    /<LazyFold\s+id="reputation"/,
    /<ReputationPanel\s+bare\s+session=/,
    /<LazyFold\s+id="concurrency"\s+label="Requests running together"/,
    /<ReputationPanel\s+concurrencyOnly/,
    /<ConcurrencyHistoryPanel/,
    /<LazyFold\s+id="sessions"\s+label="Sessions"/,
    /<ProviderSessionPanel/,
  ];
  assert.doesNotMatch(screen, /<ThroughputPanel|RequestedDetails/);
  // Output by hour is a fold at Traffic's foot, its forecast box cut.
  const pulse = read('../components/dashboard/traffic-pulse.tsx');
  assert.match(
    pulse,
    /<LazyFold\s+id="output"\s+label="Output by hour"[\s\S]*?<HourlyOutputChart/,
  );
  assert.doesNotMatch(pulse, /ForecastSummary/);
  let from = 0;
  for (const pattern of order) {
    const hit = screen.slice(from).match(pattern);
    assert.ok(hit, `${pattern} missing or out of order`);
    from += hit.index + hit[0].length;
  }
  // A closed row opens when a link asks for it, and mounts nothing until then.
  assert.match(
    nav,
    /const asked = useRequestedSection\(id\);[\s\S]*?if \(asked\) setOpen\(true\);[\s\S]*?\{open && children\}/,
  );
  assert.match(
    read('../components/dashboard/lazy-fold.tsx'),
    /const asked = useRequestedSection\(id \?\? ''\);[\s\S]*?if \(asked\) setOpen\(true\);[\s\S]*?\{open && children\}/,
  );
});

test('request origins and provider locations show the top 20, with Show all', () => {
  // Andrew, Oct 19: "the list of places where compute comes from ... goes on way too long".
  assert.match(network, /const PLACES = 20;/);
  assert.match(
    network,
    /\(allOrigins \? demand : demand\.slice\(0, PLACES\)\)\.map/,
  );
  assert.match(
    network,
    /\(allLocations \? supply : supply\.slice\(0, PLACES\)\)\.map/,
  );
  assert.match(network, /`Show all \$\{supply\.length\} places`/);
  assert.match(network, /`Show all \$\{demand\.length\} places`/);
});

test('Analysis keeps its cards when Autopilot takes or hands back the Control layout', () => {
  // A user report (JMe, Oct 22): the Demand over time model picks reset when Darkbloom was
  // started from a shell outside BloomGauge. Control returns one of two layouts by Autopilot's
  // enrolled flag, and Analysis is the first child of the normal one and the second of the
  // Autopilot one. Unkeyed, React unmounts and mounts it on every flip, and each card in it
  // (period, metric, model picks, open rows) starts over; the key finds it in either place.
  const tab = read('../components/dashboard/optimizer-tab.tsx');
  assert.match(tab, /import \{ Fragment, /);
  assert.match(tab, /const analysis = \(\s*<Fragment key="analysis">/);
  assert.equal(tab.match(/<\/Fragment>/g)?.length, 1);
  // Oct 29: one layout under Autopilot too, so the element is placed once; Network is built
  // once, inside it.
  assert.equal(tab.match(/\{analysis\}/g)?.length, 1);
  assert.equal(tab.match(/<NetworkView\b/g)?.length, 1);
});
