// TRIM-UI step 1 (beta 55, work/onboarding-2026-09-30/TRIM-UI.md): a lighter dashboard.
// Earnings/Pulse is the first page's hero, explanations sit behind ⓘ, an Autopilot Mac's
// Models tab is one notice, and cards for what this Mac can't use are hidden.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import {
  AUTOPILOT_MODELS_LINE,
  autopilotModelsLine,
  autopilotOwnsModels,
  wayBackLine,
} from './autopilot.ts';
import {
  LAYOUT_KEPT_MESSAGE,
  dashboardLayoutKey,
  defaultDashboardLayout,
  legacyDashboardLayoutKey,
  loadDashboardLayout,
  serializeDashboardLayout,
} from './dashboard-layout.ts';

const read = (file) =>
  readFileSync(new URL('../' + file, import.meta.url), 'utf8');
const page = read('app/page.tsx');
const pulse = read('components/dashboard/earnings-pulse.tsx');
const bars = read('components/dashboard/pulse-hourly-bars.tsx');
const demand = read('components/dashboard/demand-glance.tsx');
const daily = read('components/dashboard/daily-earnings.tsx');
const layout = read('components/dashboard/earnings-layout.tsx');
const tip = read('components/dashboard/info-tip.tsx');
const css = read('app/globals.css');
const tab = read('components/dashboard/optimizer-tab.tsx');
const widgets = read('components/dashboard/widgets.tsx');

test('Overview order: the hero first, then Model demand and Your earning days; the rest opt-in', () => {
  for (const mobile of [false, true]) {
    const d = defaultDashboardLayout(mobile);
    const shown = d.order.filter((id) => !d.hidden.includes(id));
    // The hero's balance line stands in for the Balance and Lifetime tiles (Andrew, Oct 6
    // round 2: the tile "takes up far too much space for what it conveys").
    assert.deepEqual(shown, ['pulse', 'demand', 'daily']);
    assert.equal(d.widths.pulse, 'full');
    // Moved off the first page: the money tiles, the throughput and session tiles, the Live
    // optimizer (Models), the stacked Earnings chart (Charts), the power cards.
    for (const id of [
      'balance',
      'lifetime',
      'throughput',
      'requests',
      'optimizer',
      'earnings',
      'power',
      'gpu',
      'powerHistory',
    ])
      assert.ok(d.hidden.includes(id), `${id} is opt-in`);
  }
});

test('nothing above the hero but notices: no page heading, summary line, tagline or eyebrow on Overview', () => {
  // 1.62 polish: the old page heading (always hidden by CSS) is gone from every Mac screen.
  assert.doesNotMatch(page, /desktop-page-heading|LOCAL COMPUTE/);
  assert.doesNotMatch(page, /YOUR MAC, IN VIEW/);
  assert.doesNotMatch(page, /<OverviewSummary/);
  assert.doesNotMatch(pulse, /Watch the little credits add up/);
  // Andrew (Oct 6): no reading row above the gauge (it repeated the pulse). The gauge
  // shows $/h now, the pill the model; the one small line under the gauge keeps the
  // serving state. 1.62 polish: Today is the glance's tile, not a suffix here too.
  assert.doesNotMatch(
    pulse,
    /pulse-hero-stats|>Today so far<|>This hour<|>Serving<\/span>/,
  );
  assert.match(
    pulse,
    /<p className="small muted pulse-reading-note">\s*\{settingUp \? 'Not serving yet' : state\}\s*<\/p>/,
  );
  assert.doesNotMatch(pulse, /` · Today \$\{money\(today\)\}`/);
  assert.match(bars, /This hour → ≈\{money\(bars\.current\.projected\)\}/);
  // The traffic gauge left the hero for More → Activity.
  assert.doesNotMatch(pulse, /<TrafficPulse/);
  assert.match(
    page,
    /<AppScreen name="activity">\s*<div className="analysis-stack">\s*<section id="throughput" className="screen-section">\s*<TrafficPulse/,
  );
});

test('Edit layout lives in a small ⋯ menu; the "Your dashboard" header is gone', () => {
  assert.doesNotMatch(layout, /Your dashboard\s*<\/strong>|LayoutDashboard/);
  assert.doesNotMatch(layout, /layout · saved on this browser`\s*\}/);
  assert.match(layout, /<details className="layout-menu"/);
  assert.match(layout, /role="menuitem"[\s\S]*?Edit layout/);
  // Editing still saves to this browser and can be cancelled or reset.
  assert.match(layout, /Save layout/);
  assert.match(layout, /Reset layout/);
  assert.match(layout, /finish\(false\)/);
});

test('ⓘ: the text is in the page but hidden until opened, from the keyboard too', () => {
  assert.match(
    tip,
    /<button[\s\S]*?aria-expanded=\{open\}[\s\S]*?aria-controls=\{id\}/,
  );
  assert.match(
    tip,
    /<span id=\{id\} role="note" className="info-tip-text" hidden=\{!open\}>/,
  );
  // Inside a switch's <label>, a tap on the ⓘ or its text never flips the switch.
  assert.match(
    tip,
    /onClickCapture=\{\(event\) => \{\s*if \(!\(event\.target as HTMLElement\)\.closest\('a'\)\) event\.preventDefault\(\);/,
  );
  assert.match(tip, /event\.key === 'Escape'/);
  assert.match(css, /\.info-tip-text\[hidden\] \{\s*display: none !important;/);
  // A native button: Enter and Space open it; focus stays on the button.
  assert.doesNotMatch(tip, /tabIndex=/);
});

test('the pulse, hourly strip, Model demand and Your earning days keep their explanations behind ⓘ', () => {
  // Pulse labels → "Now"; the window, baseline, peers and sync line are in the tip.
  assert.doesNotMatch(
    pulse,
    /Confirmed-credit pace|Waiting for a verified model session|confirmed inference credits/,
  );
  assert.match(
    pulse,
    /<InfoTip label="About Now ¢\/h"[\s\S]*?\{windowText\.desktop\}[\s\S]*?Macs like yours[\s\S]*?All models \+ rewards[\s\S]*?<\/InfoTip>/,
  );
  assert.doesNotMatch(
    pulse,
    /className="small muted pulse-baseline-scope"|className="small pulse-peers"/,
  );
  // The hourly strip: no always-visible note; the sentence is the tip and the gap marker's tooltip.
  assert.doesNotMatch(bars, /className="pulse-trend-note"/);
  assert.match(bars, /<InfoTip label="About these bars"[\s\S]*?\{note\}/);
  assert.match(
    bars,
    /GAP_SENTENCE =\s*'Rate unavailable for this period: a coverage gap affects its hourly earnings\. Confirmed amounts remain included\.'/,
  );
  assert.match(bars, /className="pulse-gap-marker" title=\{GAP_SENTENCE\}/);
  assert.match(bars, /<ReferenceLine[\s\S]*?value: 'gap'/);
  // Model demand: the chart note is in a tip, not a footnote; Load now's tip is two sentences (Andrew, Oct 29).
  assert.doesNotMatch(demand, /className="footnote pay-zones-caveat"/);
  assert.match(
    demand,
    /<InfoTip\s+label="About Load now, by model"[\s\S]*?Fair, Good[\s\S]*?same number as Pays now/,
  );
  // Its chart (and that tip) left Overview (Oct 30 pass).
  assert.doesNotMatch(demand, /<InfoTip label="About this chart"/);
  // Your earning days: the compact card from Tuesday morning (Andrew, Oct 7: "Yes", over the
  // pre-55 card): one tip, no footnotes, a dash while loading.
  assert.doesNotMatch(daily, /className="footnote"/);
  assert.match(
    daily,
    /<InfoTip label="About your earning days"[\s\S]*?Compared with this Mac’s last[\s\S]*?Calendar colors use confirmed credits/,
  );
  assert.doesNotMatch(daily, /Loading confirmed daily earnings/);
  // The balance and lifetime tiles: no line under the number, the detail in the tip.
  assert.match(
    page,
    /label="Balance"[\s\S]*?info=\{`Confirmed by Darkbloom/,
  );
  assert.match(page, /label="Lifetime"[\s\S]*?info=\{/);
  assert.doesNotMatch(page, /detail=\{`Confirmed · 20s sync/);
});

test('no loading paragraphs on the first page: a dash or one word', () => {
  for (const [file, text] of [
    [
      bars,
      /Reading hourly earnings…|Reading recorded credits…|Waiting for a connection…/,
    ],
    [demand, /Loading demand…/],
    [
      pulse,
      /New paid credits will appear here|Waiting for fresh, matched credits/,
    ],
    [
      read('components/dashboard/optimizer-live.tsx'),
      /Candidate rankings will appear after|Waiting for the optimizer’s first reading/,
    ],
  ])
    assert.doesNotMatch(file, text);
});

test('an Autopilot Mac keeps the full Control tab: notice, What pays now, rules and the way back', () => {
  const view = (extra) => ({ enrolled: true, phase: 'active', ...extra });
  assert.equal(autopilotOwnsModels(view({})), true);
  assert.equal(autopilotOwnsModels(view({ phase: 'shadow' })), true); // the trial too
  assert.equal(autopilotOwnsModels(view({ phase: 'waiting' })), true);
  assert.equal(
    autopilotOwnsModels(view({ enrolled: false, phase: 'off' })),
    false,
  );
  assert.equal(autopilotOwnsModels(null), false);
  assert.equal(
    AUTOPILOT_MODELS_LINE,
    'Darkbloom manages which of this Mac’s models are loaded.',
  );
  // Andrew, Oct 29: no separate Autopilot tab any more. The same layout renders, so Manager
  // Switching Rules opens and the Models card's Manual and Manager stay reachable; Now leads
  // with the notice and What pays now in place of the off-only AutopilotCard.
  assert.doesNotMatch(tab, /if \(autopilotOwnsModels\(autopilot\)\)\s*return/);
  assert.match(tab, /const enrolled = autopilotOwnsModels\(autopilot\);/);
  assert.match(
    tab,
    /<AppScreen name="rule">[\s\S]*?<SwitchRules[\s\S]*?autopilot=\{enrolled\}/,
  );
  const now = tab.slice(tab.indexOf('<AppScreen name="now">'));
  assert.match(
    now,
    /\{enrolled \? \(\s*<>\s*<AutopilotModelsNotice view=\{autopilot!\} onView=\{setAutopilot\} \/>\s*<WhatPaysNow\s+enabled=\{tab === 'optimizer' && pageVisible && visible\('now'\)\}\s+paused=\{paused\}\s*\/>\s*<\/>\s*\) : \(\s*<AutopilotCard \/>\s*\)\}\s*<OptimizerControl/,
  );
  // The way back: Manual or Manager previewed while enrolled offers Turn off right there.
  const control = read('components/dashboard/optimizer-control.tsx');
  assert.match(
    control,
    /autopilotView\?\.enrolled &&\s*preview &&\s*preview\.mode !== 'autopilot' \?[\s\S]*?\{wayBackLine\(preview\.mode\)\}[\s\S]*?<TurnOff/,
  );
  assert.match(wayBackLine('manager'), /Turn it off, then Confirm to go back to the Manager\./);
  assert.match(wayBackLine('manual'), /Turn it off, then pick your models and Confirm\./);
  const card = read('components/dashboard/autopilot-card.tsx');
  assert.match(
    card,
    /export function AutopilotModelsNotice[\s\S]*?\{autopilotModelsLine\(view\)\}[\s\S]*?<TurnOff view=\{view\} onView=\{onView\} prominent \/>/,
  );
});

test('cards and rows for what this Mac can’t use are hidden, not explained', () => {
  // Hardware: no temperature tiles without sensors, no fan line without fans.
  assert.match(widgets, /\.filter\(\(t\) => !h \|\| t\.celsius != null\)/);
  assert.match(widgets, /\(!h \|\| \(h\.fanRPM\?\.length \?\? 0\) > 0\) && \(/);
  // Nothing on Overview says "coming soon" or "not supported".
  for (const file of [page, pulse, bars, demand, daily])
    assert.doesNotMatch(file, /coming soon|not supported/i);
});

test('always-visible footnotes on the first page: at most one per card', () => {
  const footnotes = (file) => (file.match(/className="footnote/g) ?? []).length;
  // Your earning days: the compact card (Andrew, Oct 7), no footnotes.
  assert.equal(footnotes(daily), 0);
  assert.equal(footnotes(demand), 0);
  assert.equal(footnotes(bars), 0);
  assert.equal(footnotes(page), 0);
  // The pulse's one footnote sits inside the collapsed Pulse settings; the credits footer
  // inside the collapsed Recent credits.
  assert.ok(footnotes(pulse) <= 2);
});

test('BK Onboarding review: the hero header carries the Mac and ⋯ (no Model controls link since the 1.62 polish); the banner sits under it', () => {
  // Nothing above the hero: the device line and the What's new banner moved.
  assert.match(
    page,
    /\{!\['machines', 'overview', 'tools', 'settings', 'help'\]\.includes\(\s*navigation\.screen,\s*\) && \(\s*<div className="device-scope"/,
  );
  assert.match(page, /<ReleaseNotesNotice banner=\{false\} \/>/);
  // The banner is the first thing under the hero, and the last thing in the Pulse's slot:
  // the first-week card (1.61.2) left in the 1.62 polish.
  assert.match(page, /<EarningsPulse[\s\S]*?\/>\s*<ReleaseNotesNotice \/>\s*<\/>/);
  assert.doesNotMatch(page, /FirstWeekCard/);
  assert.match(pulse, /<span className="pulse-hero-device">\{device\}<\/span>/);
  assert.match(layout, /is-under-menu/);
  assert.match(css, /\.layout-menu \{\s*position: absolute;/);
  // Model details closed by default (the gauge, meter and price sit outside it), open only
  // when this browser opened it.
  const run = read('components/dashboard/pulse-run-indicator.tsx');
  assert.match(run, /localStorage\.getItem\(MODEL_DETAILS_KEY\) === 'open'/);
  assert.match(run, /return false;/);
  // Your earning days: the compact card (Andrew, Oct 7): no outlook card, the title without the
  // tagline; the hero keeps its end-of-day chip.
  assert.doesNotMatch(
    daily,
    /className="daily-outlook"|A little every day|YOUR EARNING DAYS/,
  );
  assert.match(daily, /<h2>\s*Your earning days/);
  // Lifetime = Balance: one tile.
  assert.match(
    page,
    /if \(e\?\.lifetime != null && e\.lifetime === e\.balance\)\s*return null;/,
  );
  // Demand rows (1.61): one short line under the bar ("Load 0.41 · good from 0.17"), every
  // other fact behind the row's ⓘ, on the phone and the Mac alike.
  assert.match(demand, /<ul className="pay-zone-more">/);
  assert.match(demand, /className="pay-zone-facts"/);
  assert.doesNotMatch(demand, /facts\.slice/);
});

test('adversary: the hourly strip’s legend names the hour-end total, as the hero does', () => {
  // bars.current.projected is confirmed + remaining (lib/hourly-earnings), the hour end.
  assert.match(bars, /This hour → ≈\{money\(bars\.current\.projected\)\}/);
  assert.doesNotMatch(bars, /Rest of hour ≈/);
});

test('adversary: a layout saved before beta 55 is kept, saved under the new key, and said once', () => {
  const custom = {
    ...defaultDashboardLayout(false),
    order: [...defaultDashboardLayout(false).order].reverse(),
  };
  const v1 = serializeDashboardLayout(custom);
  // v2 wins when present.
  const v2 = serializeDashboardLayout(defaultDashboardLayout(false));
  assert.deepEqual(loadDashboardLayout(v2, v1, false), {
    layout: defaultDashboardLayout(false),
    migrated: false,
  });
  // Only v1: carried over as it was, flagged for the one-time note.
  const carried = loadDashboardLayout(null, v1, false);
  assert.equal(carried.migrated, true);
  assert.deepEqual(carried.layout.order, custom.order);
  // Cards that came after the save stay hidden (readDashboardLayout's rule).
  for (const id of ['power', 'gpu', 'powerHistory'])
    assert.ok(carried.layout.hidden.includes(id), id);
  // A v1 blob that reads as the default (or unreadable) is not "kept".
  assert.equal(loadDashboardLayout(null, 'no json', false).migrated, false);
  assert.equal(loadDashboardLayout(null, null, true).migrated, false);
  assert.match(legacyDashboardLayoutKey(true), /\.v1\.phone$/);
  assert.notEqual(legacyDashboardLayoutKey(false), dashboardLayoutKey(false));
  assert.equal(LAYOUT_KEPT_MESSAGE, 'New, lighter Overview available.');
  // The editor reads both keys, writes the carried layout under v2 and offers the lighter
  // default once: [Use it] saves it, [Keep mine] closes the notice.
  assert.match(
    layout,
    /loadDashboardLayout\(\s*localStorage\.getItem\(dashboardLayoutKey\(mobile\)\),\s*localStorage\.getItem\(legacyDashboardLayoutKey\(mobile\)\),/,
  );
  assert.match(
    layout,
    /if \(migrated\) \{[\s\S]*?localStorage\.setItem\(\s*dashboardLayoutKey\(mobile\),[\s\S]*?setKept\(true\)/,
  );
  assert.match(
    layout,
    /\{LAYOUT_KEPT_MESSAGE\}[\s\S]*?defaultDashboardLayout\(mobile\)[\s\S]*?setSaved\(lighter\)[\s\S]*?Use it[\s\S]*?Keep mine/,
  );
  assert.match(
    layout,
    /aria-label="Page options"\s*title="Page options"/,
  );
});

test('adversary: the Autopilot notice follows the phase, and the tab waits for the first reading', () => {
  const view = (phase) => ({ enrolled: true, phase });
  assert.equal(autopilotModelsLine(view('active')), AUTOPILOT_MODELS_LINE);
  assert.equal(
    autopilotModelsLine(view('transitioning')),
    AUTOPILOT_MODELS_LINE,
  );
  // Beta 58 (Andrew, Oct 8 22:0x): short lines; Turn off is the button right below.
  assert.equal(autopilotModelsLine(view('paused')), 'Autopilot is paused.');
  assert.match(autopilotModelsLine(view('waiting')), /hasn’t started it yet/);
  assert.match(autopilotModelsLine(view('shadow')), /only watching for now/);
  assert.doesNotMatch(autopilotModelsLine(view('shadow')), /chooses|choosing/);
  assert.equal(autopilotModelsLine(view(null)), 'Autopilot is on.');
  // No full tab for one poll: a dash until the view arrives (or 3 s pass).
  assert.match(
    tab,
    /if \(!autopilotKnown\)\s*return \([\s\S]*?aria-busy="true"/,
  );
  assert.match(tab, /setTimeout\(\(\) => setAutopilotKnown\(true\), 3000\)/);
  assert.ok(
    tab.indexOf('if (!autopilotKnown)') <
      tab.indexOf('<div\n      className={enrolled'),
  );
});
