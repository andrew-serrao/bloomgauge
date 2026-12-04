import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
const read = (file) =>
  readFileSync(new URL('../' + file, import.meta.url), 'utf8');
import {
  guideFor,
  guideProblems,
  guideSections,
  whyNotEarningFix,
} from './guide-content.ts';

const section = (id) => guideSections.find((s) => s.id === id);
const text = (s) =>
  [
    s.summary,
    s.note ?? '',
    ...s.steps.map((x) => `${x.title ?? ''} ${x.text}`),
  ].join(' ');
/** Every string in a value (objects and arrays), for copy guards. */
const strings = (value) =>
  typeof value === 'string'
    ? [value]
    : value && typeof value === 'object'
      ? Object.values(value).flatMap(strings)
      : [];
const guideTsx = () =>
  readFileSync(
    new URL('../components/dashboard/guide.tsx', import.meta.url),
    'utf8',
  );

test('about 800 words in closed sections: one per tab, in the tab bar’s order (pass 2)', () => {
  // Redesign pass 2 (spec §4 Help): the rows are named after today's tabs; Manager Switching
  // Rules is part of Control.
  assert.deepEqual(
    guideSections.map((s) => s.title),
    [
      'Get started',
      'Earnings',
      'Control',
      'Analysis',
      'More',
      'States you’ll see',
      'Updates',
      'Something wrong?',
    ],
  );
  // The ids stay (the website and old links use them).
  assert.deepEqual(
    guideSections.map((s) => s.id),
    [
      'start',
      'earnings',
      'models',
      'demand',
      'phone',
      'states',
      'app-updates',
      'reports',
    ],
  );
  // The tabs, as the tab bar names them.
  const nav = read('components/dashboard/app-navigation.tsx');
  for (const tab of ['Earnings', 'Control', 'Analysis', 'More'])
    assert.match(nav, new RegExp(`label: '${tab}'`), tab);
  const words = (t) => t.split(/\s+/).filter(Boolean).length;
  const total = words(guideSections.map(text).join(' '));
  assert.ok(total >= 700 && total <= 900, `${total} words`);
  // The website renders these ids next to its own (app/guide/page.tsx: updates, layout, usage).
  for (const id of ['updates', 'layout', 'usage'])
    assert.ok(!guideSections.some((s) => s.id === id), id);
  assert.equal(new Set(guideSections.map((s) => s.id)).size, guideSections.length);
});

test('the Guide names what the app shows, exactly (checked against this build)', () => {
  const all = guideSections.map(text).join(' ');
  // [the Guide's words, the file that shows them, the text there]
  for (const [words, file, shown = words] of [
    ['Agree and set up', 'lib/darkbloom-consent.ts'],
    ['Open dashboard', 'lib/setup-flow.ts'],
    ['Open at Login', 'native/App.swift', 'appMenu.addItem(withTitle:"Open at Login"'],
    ['Earnings detail', 'components/dashboard/app-navigation.tsx', "['charts', 'Earnings detail']"],
    ['Manual', 'components/dashboard/optimizer-control.tsx', '<strong>Manual</strong>'],
    ['Manager', 'components/dashboard/optimizer-control.tsx', '<strong>Manager</strong>'],
    ['Autopilot', 'components/dashboard/optimizer-control.tsx', '<strong>Autopilot</strong>'],
    ['Confirm', 'components/dashboard/mode-confirm-bar.tsx', "'Confirm'"],
    ['Recommended', 'components/dashboard/mode-confirm-bar.tsx'],
    ['Run for', 'components/dashboard/mode-confirm-bar.tsx'],
    ['Then', 'lib/mode-confirm.ts', "label: 'Back to what runs now'"],
    ['End trial', 'components/dashboard/optimizer-control.tsx'],
    ['End trip', 'components/dashboard/optimizer-control.tsx'],
    ['End trip', 'components/dashboard/switch-rules.tsx'],
    ['Control → Manager Switching Rules', 'components/dashboard/app-navigation.tsx', "['rule', 'Manager Switching Rules']"],
    ['Allowed', 'components/dashboard/switch-rules-row.tsx', "'Allowed'"],
    ['Switch at', 'components/dashboard/switch-rules-row.tsx'],
    ['Back below', 'components/dashboard/switch-rules-row.tsx'],
    ['Custom rules', 'components/dashboard/switch-rules.tsx', "['custom', 'Custom rules']"],
    ['Enable phone access', 'components/dashboard/phone-access.tsx', "'Enable phone access'"],
    ['Phone access address', 'components/dashboard/my-macs.tsx'],
    ['Watch my other Macs', 'lib/setup-flow.ts', "title: 'Watch my other Macs'"],
    ['Add another Mac', 'lib/add-another-mac.ts'],
    ['Check for updates', 'components/dashboard/update-settings.tsx'],
    ['Update BloomGauge automatically', 'components/dashboard/update-settings.tsx'],
    // Pass 3: release notes have one name, What's new (the card keeps its id).
    ['What’s new', 'lib/whats-changed.ts', 'What’s new in BloomGauge'],
    ['Report a problem', 'components/dashboard/help-screen.tsx'],
    ['Ask in Slack', 'components/dashboard/help-screen.tsx'],
    ['Send problem reports automatically', 'lib/privacy.ts'],
    ['More → Settings → Privacy', 'lib/privacy.ts'],
  ]) {
    assert.ok(all.includes(words), words);
    assert.ok(read(file).includes(shown), `${shown} in ${file}`);
  }
  // The home's cards by their titles, as My Macs shows them (pass 2: Now, Totals, What pays now).
  assert.deepEqual(
    section('earnings').steps.filter((s) => s.title).map((s) => s.title),
    ['Now ¢/h', 'Totals', 'What pays now'],
  );
  const home = read('components/dashboard/home-glance.tsx');
  for (const label of ['Today', 'Last 7 days', 'Balance', 'Earned in total'])
    assert.match(home, new RegExp(`label="${label}"`), label);
  assert.match(read('components/dashboard/what-pays-now.tsx'), /What pays now/);
  // Settings has the Phone access row the More section names (pass 2).
  assert.match(
    read('components/dashboard/settings-screen.tsx'),
    /label="Phone access"/,
  );
  // The modes, as Control → Now shows them (Off · Manual (pin) · Manager on).
  assert.deepEqual(
    section('models').steps.filter((s) => s.title).map((s) => s.title),
    ['Manual', 'Manager', 'Autopilot'],
  );
  // Each state word from lib/glossary.ts, in its order.
  const states = section('states').steps[0].text;
  let at = -1;
  for (const word of ['Serving', 'Waiting for paid jobs', 'Loading', 'Switching', 'Stopped', 'Offline', "Can't reach", 'Not earning']) {
    const next = states.indexOf(word);
    assert.ok(next > at, word);
    at = next;
  }
  assert.match(read('lib/glossary.ts'), /"Can't reach"/);
  // Not in this build (BK Onboarding's draft had them): checked and left out.
  assert.doesNotMatch(all, /1\.5×|45 minutes|in stages|Glance|Phone access →/);
  // Stale paths (spec §6): none of the old places.
  assert.doesNotMatch(
    JSON.stringify([guideSections, guideProblems]),
    /More → Throughput|Manager’s rule|Manager's rule|the Demand tab|provider roster|Control → Now → Notifications|Outstanding|warm Mac|warm hours/,
  );
});

test('a build without the “Why not earning?” screen never names it (the public tree)', () => {
  // With the screen: the whole Guide, as the website shows it.
  assert.deepEqual(guideFor(true), {
    sections: guideSections,
    problems: guideProblems,
  });
  const other = (guide) => guide.problems.find((p) => p.id === 'other');
  assert.equal(other(guideFor(true)).fixes[0], whyNotEarningFix);
  assert.match(whyNotEarningFix, /^Open More → Why not earning\?/);
  // Without it (Review W2-B S4, W2-C N13): no step about it or the Reliability card, no fix
  // that points to it. Every section stays.
  const without = guideFor(false);
  assert.deepEqual(
    without.sections.map((s) => s.id),
    guideSections.filter((s) => !s.needsWhy).map((s) => s.id),
  );
  const whySteps = guideSections.flatMap((s) => s.steps.filter((x) => x.needsWhy));
  assert.ok(whySteps.length >= 3);
  for (const step of whySteps)
    assert.match(step.text, /Why not earning|Reliability/, step.text);
  assert.deepEqual(other(without).fixes, [
    'Send a report from More → Help, or email support@bloomgauge.io.',
  ]);
  assert.deepEqual(
    without.problems.map((p) => p.id),
    guideProblems.map((p) => p.id),
  );
  assert.doesNotMatch(
    strings(without).join(' '),
    /Why not earning|See why|Reliability/,
  );
  assert.equal(other(guideFor(true)).fixes.length, 2); // the data itself is untouched
  // The in-app Guide renders only what this build has, as What's changed does.
  assert.match(guideTsx(), /guideFor\(GuardianWhy !== null\)/);
  assert.match(
    guideTsx(),
    /import \{ GuardianWhy \} from '\.\/optional-parts'/,
  );
  assert.doesNotMatch(guideTsx(), /guideSections|guideProblems/);
});

test('Help: closed rows, Troubleshooting before the Guide, the actions first', () => {
  const tsx = guideTsx();
  // Title only until opened: one <details> per section and per symptom.
  assert.match(tsx, /<details\s+key=\{problem\.id\}/);
  assert.match(tsx, /<details\s+key=\{section\.id\}/);
  assert.match(tsx, /<summary>\{problem\.symptom\}<\/summary>/);
  assert.match(tsx, /<summary>\{section\.title\}<\/summary>/);
  const screen = read('components/dashboard/help-screen.tsx');
  const order = ['<HelpActions />', '<Troubleshooting>', '<Guide />', '<AboutBloom />'].map(
    (part) => screen.indexOf(part),
  );
  assert.ok(order.every((at, i) => at > 0 && (i === 0 || at > order[i - 1])), order.join());
  const actions = screen.slice(
    screen.indexOf('export function HelpActions'),
    screen.indexOf('export function HelpScreen'),
  );
  const buttons = ['Report a problem', 'Why not earning?', 'Ask in Slack', '<DarkbloomSignIn source="why"'].map(
    (part) => actions.indexOf(part),
  );
  assert.ok(buttons.every((at, i) => at > 0 && (i === 0 || at > buttons[i - 1])), buttons.join());
  // 1.62 polish: App updates is its own card, right under the actions in #feedback; 1.63: Export my data after it.
  assert.match(
    screen,
    /<section id="feedback" className="screen-section">\s*<HelpActions \/>\s*<UpdateSettings embedded \/>\s*<ExportData \/>\s*<ActivityLog \/>\s*<\/section>/,
  );
  // The automatic-updates switch stays here, beside Check for updates (Andrew, Oct 6).
  assert.match(
    read('components/dashboard/update-settings.tsx'),
    /label="Check for updates"[\s\S]*?label="Update BloomGauge automatically"/,
  );
  // Troubleshooting's order: the symptoms people hit most first.
  assert.deepEqual(guideProblems.slice(0, 4).map((p) => p.id), ['setup', 'login', 'sleep', 'roster']);
});

test('no Guide text says “alarm”: that feature is the Offline notice', () => {
  const texts = strings([guideSections, guideProblems]);
  assert.ok(texts.length > 80);
  for (const line of texts) assert.doesNotMatch(line, /alarm/i, line);
  assert.doesNotMatch(guideTsx(), /alarm/i);
});

test('the Guide’s sign-in timing matches what the collector does', () => {
  const login = guideProblems.find((p) => p.id === 'login');
  const fixes = login.fixes.join(' ');
  assert.match(fixes, /within seconds and always within a minute/);
  assert.doesNotMatch(fixes, /Wait about a minute/);
  // The promise holds: the login file is checked every few seconds during any wait, and a
  // missing login never backs off past a minute.
  const collector = readFileSync(
    new URL('../native/collector.py', import.meta.url),
    'utf8',
  );
  const seconds = (name) =>
    Number(new RegExp(`^${name} = (\\d+)$`, 'm').exec(collector)?.[1]);
  assert.ok(seconds('LOGIN_WATCH_SECONDS') <= 10);
  assert.ok(seconds('MISSING_LOGIN_MAX_SECONDS') <= 60);
  assert.match(collector, /if self\.wait_for_login\(delay, before\):/);
});

test('the Guide says where Darkbloom setup steps are', () => {
  const setup = guideProblems.find((p) => p.id === 'setup');
  assert.match(setup.symptom, /Darkbloom needs setup/);
  // In-app setup first; where BloomGauge can't, Darkbloom's own site. Never Terminal.
  assert.match(
    setup.fixes[0],
    /^Open Overview and press Agree and set up\. BloomGauge installs Darkbloom, signs it in/,
  );
  assert.doesNotMatch(setup.fixes[0], /Terminal/);
  assert.equal(
    setup.fixes[1],
    'If BloomGauge can’t set it up (for example a developer build of Darkbloom), install Darkbloom from darkbloom.dev, then reopen BloomGauge.',
  );
  assert.match(setup.fixes.join(' '), /few minutes, sometimes a few hours/);
});

test('the Guide asks for no darkbloom command, and names Terminal only to say it isn’t needed (Andrew, Oct 1)', () => {
  for (const line of strings({
    guideSections,
    guideProblems,
    whyNotEarningFix,
  })) {
    assert.doesNotMatch(
      line,
      /\bdarkbloom (?:status|stop|start|restart|login|logout|models|update)\b|security add-generic-password/,
      line,
    );
    if (/Terminal/.test(line))
      assert.match(line, /with no Terminal|No Terminal needed/, line);
  }
});

test('the Guide uses the glossary words: no pace, how busy, demand as a number, forecasts', () => {
  const all = JSON.stringify([guideSections, guideProblems]);
  assert.doesNotMatch(
    all,
    /\bpace\b|how busy|Demand has to stay|forecasts?|outlook|tokens\s*\/\s*(min|s)\b|Warm & serving|spot price|uptime|[Oo]ptimi[sz]er/i,
  );
  assert.match(all, /Load: requests per Mac serving it right now/);
  assert.match(all, /“2\.1× usual”/);
  // Since Oct 27 the zones sit on the owner's own levels (lib/pay-zones.ts cardYardstick), not home.
  assert.match(all, /on the Fair, Good and Great you set under Model demand’s zones\. On fire is above your Mac’s best hours/);
  assert.doesNotMatch(all, /compared with your home model/);
  // Until the owner sets them there are no words (cardYardstick 'unset'), never a moving scale.
  assert.match(all, /Until you set them, there are no words\./);
  assert.doesNotMatch(all, /home model’s usual|On day one/);
  assert.match(read('lib/glossary.ts'), /until 24 warm hours, what Gemma usually pays on this Mac, else\s*\/\/\s+on Macs like it/);
  assert.doesNotMatch(read('lib/glossary.ts'), /home's usual/);
});
