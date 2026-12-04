import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';

const read = (name) =>
  readFileSync(
    new URL(`../components/dashboard/${name}`, import.meta.url),
    'utf8',
  );

/** Each pattern must match after the end of the one before it: the order of a page's blocks. */
function inOrder(source, patterns) {
  let from = 0;
  for (const pattern of patterns) {
    const rest = source.slice(from);
    const hit = rest.match(pattern);
    assert.ok(
      hit,
      `${pattern} is missing, or sits before the block it follows`,
    );
    from += hit.index + hit[0].length;
  }
}

const tab = read('optimizer-tab.tsx');

const screenOf = (source, name) =>
  source.slice(
    source.indexOf(`<AppScreen name="${name}">`),
    source.indexOf(
      '</AppScreen>',
      source.indexOf(`<AppScreen name="${name}">`),
    ),
  );
const screen = screenOf(tab, 'history');
const network = read('network-tab.tsx');
const bar = tab.slice(
  tab.indexOf('const analysisBar = ('),
  tab.indexOf('const analysis = ('),
);

test('1.63: Models has no views to switch; one Model menu and one period set Models', () => {
  // Andrew, Oct 18: Demand and Analysis showed the same things behind too many tabs.
  assert.doesNotMatch(tab, /model-result-views|resultsView|setResultsView/);
  assert.equal(bar.match(/<RangePicker/g).length, 1);
  assert.doesNotMatch(screen, /<RangePicker/);
  // Network has no Model menu or period of its own above it (each chart keeps its own window).
  assert.doesNotMatch(network, /analysisBar|label="Analysis period"/);
  // Redesign pass 2: the screen is one stack of cards (analysis-screens.css).
  assert.match(
    screen,
    /^<AppScreen name="history">\s*<div className="analysis-stack">\s*\{error && [\s\S]*?<\/p>\s*\)\}\s*\{analysisBar\}/,
  );
  assert.match(
    bar,
    /<div className="analysis-range">\s*<span aria-hidden="true">Model<\/span>\s*<Choice\s+value=\{chartModel \|\| 'all'\}[\s\S]*?<span aria-hidden="true">Period<\/span>\s*<RangePicker\s+value=\{range\}\s+onChange=\{setRange\}\s+label="Analysis period"\s+presets=\{\['24h', '7d', '30d', '90d', 'all', 'custom'\]\}/,
  );
  // Top to bottom: the model and the period, then the models (Over time, the table, the best
  // model at each load). The closed demand row is on Network.
  inOrder(screen, [
    /\{analysisBar\}/,
    /<ModelScores/,
    /<AnalysisCompare/,
    /<\/ModelScores>/,
  ]);
  assert.doesNotMatch(screen, /<DemandReach/);
  // Redesign pass 2: "Is demand reaching your Mac?" is a card on Activity, not a closed row.
  assert.match(
    read('model-research.tsx'),
    /<h2>Is demand reaching your Mac\?<\/h2>/,
  );
  assert.doesNotMatch(
    read('model-research.tsx'),
    /<summary>Is demand reaching your Mac\?<\/summary>/,
  );
});

test('1.63: a link from another screen opens the page of every model, on the best-at-each-load table', () => {
  assert.match(
    tab,
    /const request = consumeAnalysisCompare\(\);\s*if \(!request\) return;\s*setChartModel\(''\);/,
  );
  // 1.62 polish: a nav row (›), the card's one link.
  assert.match(
    read('compare-by-load-link.tsx'),
    /<NavRow\s+label="Compare models"/,
  );
});

test('All models is the default and stays picked: no reading picks a model by itself', () => {
  // Andrew, Oct 19 (phone): All models snapped back to one model while he scrolled. The 30-second
  // Manager reading set the open model to the serving one whenever none was picked.
  assert.match(tab, /const \[chartModel, setChartModel\] = useState\(''\)/);
  const sets = [...tab.matchAll(/setChartModel\(([^;]*?)\)[;,\n]/g)].map(
    (m) => m[1],
  );
  for (const arg of sets)
    assert.doesNotMatch(arg, /currentModel|models\[0\]|previous/, arg);
  assert.match(
    bar,
    /onChange=\{\(v\) => setChartModel\(v === 'all' \? '' : v\)\}/,
  );
});

test('1.63: Over time first, then the models table, then the best model at each load, read only while it shows', () => {
  assert.match(
    screen,
    /<ModelScores\s+pay=\{pay\}\s+enabled=\{!chartModel && visible\('history'\)\}\s+paused=\{paused\}\s+own=\{ownPay\}\s+ownReady=\{rangeMatches\}\s+win=\{payWindow\}\s+onWin=\{setPayWindow\}\s*>\s*<section className="panel analysis-landing" hidden=\{!!chartModel\}>\s*<AnalysisCompare\s+enabled=\{!chartModel && visible\('history'\)\}\s+paused=\{paused\}\s+focus=\{compareFocus\}\s+range=\{range\}\s*\/>\s*<\/section>\s*\{\/\*[\s\S]*?\*\/\}\s*\{!chartModel && visible\('history'\) && \(\s*<DemandGlance paused=\{paused\} zonesOnly \/>\s*\)\}\s*<\/ModelScores>/,
  );
  const scores = read('model-scores.tsx');
  // Redesign pass 2 (spec §4 Models): the answer first, which model pays best and its table;
  // then the best model at each load (children); then Over time. Ben's credit moved to Overview's
  // Expected pay by model (Andrew, Oct 29).
  inOrder(scores.slice(scores.indexOf('export function ModelScores')), [
    /aria-label="Models"/,
    /<h2>Which model pays best<\/h2>/,
    /<strong>\{label\(top\.id\)\} pays best now\.<\/strong>/,
    /className="scores-rank"/,
    /\{children\}/,
    /aria-label="Over time"/,
    /<PayOverTimeChart/,
  ]);
  // Andrew (Oct 20): a model has one colour on every screen, its own (modelColor), and the
  // table's swatches match the lines.
  assert.match(
    scores,
    /ids\.includes\(id\)\s*\? \{ color: modelColor\(id\), dash: modelDash\(id\) \}\s*: null/,
  );
  assert.match(scores, /const look = seriesLook\(ids, line\.id\);/);
  assert.match(scores, /const look = seriesLook\(shown, r\.id\);/);
  // A row is not a button: one model's page is picked in the Model menu.
  assert.doesNotMatch(scores, /onModel/);
  // The window is picked under the chart (1 d, 3 d, 7 d, 30 d, Andrew Oct 22), the same picker on
  // every screen; the average is not picked.
  // Overview's Expected pay over time offers the same pills without 30 d (Oct 28).
  assert.match(scores, /windows = SCORE_WINDOWS,/);
  assert.match(scores, /\{windows\.map\(/);
  assert.doesNotMatch(scores, /SCORE_AVERAGES\.map/);
  assert.match(
    read('analysis-compare.tsx'),
    /<section\s+className="analysis-compare"/,
  );
});

test("1.63: a model's page: its numbers, pay at each load, over time, when it pays, then its evidence", () => {
  inOrder(screen, [
    /<ModelHead/,
    /<AnalysisCompare\s+enabled=\{visible\('history'\)\}\s+paused=\{paused\}\s+only=\{chartModel\}\s+range=\{range\}\s*\/>/,
    /<TimeChart/,
    // Redesign pass 2: When it pays you came back from Network, then the evidence; both are
    // the kit's folds (lazy-fold.tsx), which read nothing until opened.
    /<LazyFold\s+id="when-it-pays"\s+label="When it pays you"/,
    /<LazyFold\s+label="Every period on this Mac"/,
    /<DemandBaselines\s+range=\{range\}\s+paused=\{paused\}\s+enabled=\{visible\('history'\)\}\s+auto=\{data\?\.demandAuto\}\s+model=\{chartModel\}\s+onModel=\{setChartModel\}\s+fixed\s*\/>/,
  ]);
  assert.match(tab, /!visible\('history'\) \|\|\s*!chartModel/);
  // Saved history went: its trends are Over time, its matched demand the evidence's.
  assert.doesNotMatch(tab, /<ModelHistory/);
  assert.doesNotMatch(screen, /optimizer-times|<summary>Evidence/);
});

test('redesign pass 2: When it pays you is on Models, Is demand reaching your Mac? on Activity', () => {
  // Andrew, Oct 19: "'demand' and 'network' should be the same tab". Pass 2 (spec §4): Network
  // is the network's; this Mac's rows went to Models (When it pays you, folded) and Activity
  // (Is demand reaching your Mac?, a card).
  assert.doesNotMatch(tab, /<AppScreen name="demand">/);
  assert.match(tab, /<NetworkView\s+paused=\{paused\}\s+model=\{chartModel\}/);
  assert.doesNotMatch(network, /whenItPays|<WhenItPays|reach=|<DemandReach/);
  inOrder(screen, [
    /<FoldCard label="This Mac's pay by time of day">/,
    /<LazyFold\s+id="when-it-pays"/,
    /<WhenItPays\s+slots=\{\s*chartModel\s*\? \[chosen\?\.evidence\.timeSlots \?\? \[\]\]\s*: comparisonModels\.map\(\(m\) => m\.evidence\.timeSlots \?\? \[\]\)\s*\}/,
  ]);
  const page = read('../../app/page.tsx');
  const activity = page.slice(
    page.indexOf('<AppScreen name="activity">'),
    page.indexOf('</AppScreen>', page.indexOf('<AppScreen name="activity">')),
  );
  assert.match(activity, /<DemandReach\s+paused=/);
  assert.match(
    read('model-research.tsx'),
    /id="demand-reach"[\s\S]*?<h2>Is demand reaching your Mac\?<\/h2>/,
  );
  // Models and Network read the same pay and the same picked period.
  assert.match(
    tab,
    /const analysisShown = visible\('history'\) \|\| visible\('network'\);/,
  );
  assert.match(tab, /const pay = usePayNow\(\s*analysisShown,/);
  // The purple chart: Macs like yours' Last 24 hours, one component for both places.
  const mly = read('macs-like-yours.tsx');
  assert.match(
    mly,
    /<LastDayChart view=\{view\} model=\{model\} priced=\{priced\} \/>/,
  );
  const chart = mly.slice(mly.indexOf('export function LastDayChart'));
  assert.match(
    chart,
    /dataKey="band"\s+stroke="none"\s+fill="var\(--c-ac98ff\)"/,
  );
  assert.match(chart, /dataKey="median"\s+stroke="var\(--c-ac98ff\)"/);
  // Each hour is neutral: green = pays well only (polish 1.62).
  assert.match(chart, /dataKey="value"\s+stroke="var\(--foreground\)"/);
  assert.doesNotMatch(chart, /c-82efb5/);
});

test('1.63: purple means typical or forecast only on Analysis', () => {
  const forecast = read('forecast.tsx');
  // Recorded output is neutral: green = pays well only (polish 1.62).
  assert.match(
    forecast,
    /dataKey="outputTokens"\s+stackId="output"[\s\S]{0,300}?fill="var\(--muted-foreground\)"/,
  );
  assert.doesNotMatch(forecast, /c-82efb5/);
  assert.match(
    forecast,
    /dataKey="projected"\s+stackId="output"\s+fill="var\(--c-a995ff\)"/,
  );
  assert.match(
    read('demand-baselines.tsx'),
    /name="Weekend"[\s\S]{0,160}?fill="var\(--c-f3c57e\)"/,
  );
});

test('1.63: under Autopilot, Analysis still shows; the notice leads Now', () => {
  // Oct 29: one layout for every mode, so Analysis is always its first child.
  assert.match(tab, /className=\{enrolled \? 'optimizer-view autopilot-owns-models' : 'optimizer-view'\}\s*>\s*\{analysis\}/);
  assert.match(
    tab,
    /<AppScreen name="now">[\s\S]*?\{enrolled \? \(\s*<>\s*<AutopilotModelsNotice view=\{autopilot!\} onView=\{setAutopilot\} \/>\s*<WhatPaysNow\s+enabled=\{tab === 'optimizer' && pageVisible && visible\('now'\)\}/,
  );
});

test('1.62: the Manager snapshot covers the picked range on Analysis, and the poll restarts only when that changes', () => {
  assert.match(
    tab,
    /const snapshotRange = snapshotKey\(\{\s*analysis: analysisShown,\s*rangeKey,\s*\}\);\s*const dayOnly = snapshotRange === DAY_KEY;/,
  );
  assert.match(tab, /bounds\(dayOnly \? \{ preset: '24h' \} : range\)/);
  assert.match(tab, /setLoadedRangeKey\(snapshotRange\);/);
  assert.match(
    tab,
    /\}, \[snapshotRange, pageVisible, tab, analyticsVisible, refreshRevision\]\);/,
  );
});

test('1.62: the page reads graph, chart, table, then the period tables', () => {
  const baselines = read('demand-baselines.tsx');
  inOrder(baselines, [
    /className="baseline-toolbar"/,
    /className="baseline-chart-heading"/,
    /className="baseline-chart-caption"/,
    /className="baseline-stats"/,
    /\n {6}\{children\}\n/,
    /<details className="baseline-detail" open>/,
  ]);
  const compare = read('analysis-compare.tsx');
  const page = compare.slice(compare.indexOf('className="analysis-compare"'));
  inOrder(page, [
    /className="analysis-compare-title"/,
    /\{explainText\(basis, axis\)\}/,
    /className="analysis-compare-source"/,
    /className="analysis-compare-pick"/,
    /\{chart\}/,
    /\{body\}/,
  ]);
  // One "best now" answer: Models' "X pays best now". No "Right now, X pays most" line here
  // (polish 1.62); the table's Right now row stays.
  assert.doesNotMatch(compare, /analysis-compare-answer|answerParts/);
  assert.match(compare, /title: 'Right now', cells: table\.now/);
  // The chart is on the page, not behind a toggle.
  assert.doesNotMatch(compare, /Show as chart|chartOpen/);
});

test('1.62: the model(s) this Mac serves carry a tag in the table header', () => {
  assert.match(
    read('analysis-compare.tsx'),
    /serving\.includes\(id\) && \(\s*<span className="analysis-compare-serving">serving<\/span>/,
  );
});

test('1.62: no Choose models view (it repeated Control); Top accounts sits on Network', () => {
  // Andrew, Oct 18: its checklist edited Control's plan and was locked while Manager ran.
  assert.doesNotMatch(
    tab,
    /resultsView === 'choose'|Models BloomGauge may switch between/,
  );
  assert.doesNotMatch(tab, /<TopAccounts/);
  assert.match(
    network,
    /<TopAccounts enabled=\{screenActive\} paused=\{paused\} bare \/>/,
  );
  // Control > Demand's Experimental scores tab is gone; Best model reads the same readings.
  assert.doesNotMatch(
    read('model-research.tsx'),
    /Experimental scores|function Opportunities/,
  );
});

test('Overview: Model demand leads with Pays now, by model; load and requests fold away', () => {
  // Andrew (Oct 20): the home is back as it was before the redesign install.
  assert.match(
    read('../../app/page.tsx'),
    /<DemandGlance paused=\{paused\} pay \/>/,
  );
  const glance = read('demand-glance.tsx');
  // Demand over time left Overview (Andrew, Oct 30 pass): Analysis › Network has the chart.
  assert.doesNotMatch(glance, /<details\s+className="demand-glance-chart"/);
  // Andrew (Oct 29): Pays now, by model leads the card, then Expected pay by model over time
  // (estimates, display only), then Load now, by model, which stays on Analysis › Models too.
  assert.match(glance, /const payNow = usePayNow\(pay, paused, '1d', NOW_AVERAGE\);/);
  inOrder(glance.slice(glance.indexOf('export const DemandGlance')), [
    /<div className="eyebrow">MODEL DEMAND<\/div>\s*\{!pay && zonesHead\}/,
    /\{pay && <PayNowGlance pay=\{payNow\}( paused=\{paused\})? \/>\}/,
    /\{pay && \(\s*<ExpectedPayOverTime\s+pay=\{payNow\}/,
    /\{pay && rows\.length > 0 && \(\s*<div className="demand-glance-zones-head">\{zonesHead\}<\/div>/,
    /\{rows\.length > 0 && \(\s*<div className="pay-zones">/,
  ]);
  // The ranked ranges in place of the curve's lines (Andrew, Oct 27), the same list as What
  // pays now, on the expected pay of the day's readings.
  const home = glance.slice(glance.indexOf('function PayNowGlance'));
  assert.match(home, /aria-label=\{PAYS_NOW_TITLE\}/);
  assert.match(home, /<PaysNowRanges pay=\{pay\}( list=\{list\})? \/>/);
  assert.doesNotMatch(glance, /<PayOverTimeChart|rowEstimate\(/);
  // Under Autopilot, Control shows What pays now (redesign pass 2), not the old card.
  assert.match(
    tab,
    /<WhatPaysNow\s+enabled=\{tab === 'optimizer' && pageVisible && visible\('now'\)\}/,
  );
  // The only card on that tab is Load now, by model, on Analysis › Models (Oct 28; also on Overview since Oct 29).
  assert.equal(tab.match(/<DemandGlance\b/g).length, 1);
  assert.match(tab, /<DemandGlance paused=\{paused\} zonesOnly \/>/);
});

test('polish 1.62: Demand over time opens on Load; its table is one tap away, picking is not', () => {
  const demand = read('model-demand.tsx');
  // Activity by model opens on requests, so Demand over time opens on Load (per warm Mac).
  assert.match(demand, /useState<Metric>\('pressure'\)/);
  assert.match(
    read('network-contributions.tsx'),
    /useState<ContributionMetric>\('activity'\)/,
  );
  // Models are added above the chart; the 8-column table sits in a closed "All models" row
  // (redesign pass 2: both are the kit's one fold, FoldRow).
  inOrder(demand, [
    /<FoldRow\s+label="Models on the chart"/,
    /<TimeChart/,
    /<StdRows foot>\s*<FoldRow\s+label="All models"/,
    /<Table className="model-demand-table">/,
    /<\/FoldRow>/,
  ]);
  assert.doesNotMatch(demand, /<details|\bopen\b|in the table/);
});

test('polish 1.62: green = pays well only, purple = typical or forecast only', () => {
  // Every model, now and the price list: warm Macs and price bars are neutral.
  assert.match(
    read('analysis-demand.css'),
    /\.model-prices-name i b \{[^}]*background: var\(--muted-foreground\);/,
  );
  // Workload: neutral tiles and pill; sizes in info blue and neutral.
  const workload = read('workload.tsx');
  assert.match(
    workload,
    /key: 'meanOutput', label: 'Output', color: 'var\(--muted-foreground\)'/,
  );
  assert.doesNotMatch(workload, /c-b49cff|'good'/);
  const globals = read('../../app/globals.css');
  assert.match(
    globals,
    /\.workload-stats strong \{[^}]*color: var\(--foreground\);/,
  );
  assert.match(
    globals,
    /\.workload-stats > div \{[^}]*border: 1px solid var\(--border\);/,
  );
  // Is demand reaching your Mac?: no purple series or markers, supply is neutral.
  const research = read('model-research.tsx');
  assert.doesNotMatch(research, /c-b49cff|c-ad9aff/);
  // Its network chart (Running, Macs serving, Waiting) left in the Oct 30 pass.
  assert.doesNotMatch(research, /label: 'Macs serving'/);
  assert.doesNotMatch(research, /[Pp]urple markers/);
  // Concurrency history: Generating in info blue, the rest neutral.
  const concurrency = read('operating-history.tsx');
  assert.match(concurrency, /label: 'Generating', color: 'var\(--c-91bcff\)'/);
  assert.doesNotMatch(concurrency, /c-b49cff/);
  assert.match(
    concurrency,
    /label: 'Network reputation',\s*color: 'var\(--foreground\)'/,
  );
});

test('polish 1.62: pay per hour in Evidence and "Is demand reaching your Mac?" reads ¢/h', () => {
  const baselines = read('demand-baselines.tsx');
  const research = read('model-research.tsx');
  for (const [name, text] of [
    ['demand-baselines', baselines],
    ['model-research', research],
  ]) {
    assert.doesNotMatch(
      text,
      /USD \/ (hr|warm hour)|\$ \/ hour|paid \$\/h|\/ warm hr/,
      name,
    );
    // The formatter the rest of Analysis uses, on the stored USD (display only).
    assert.match(text, /centsText\([a-z]+ \* 100\)/, name);
  }
  assert.equal(baselines.match(/<th>¢\/h<\/th>/g).length, 2);
  assert.match(research, /<h3>This Mac · paid ¢\/h<\/h3>/);
});
