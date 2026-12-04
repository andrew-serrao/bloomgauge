// Beta 56 "Simpler layout, step 2" (TRIM-UI "LOCKED NAV MAP"): every screen id an earlier
// build used still opens somewhere, from every entry point, and notifications name the new
// ids.
import assert from 'node:assert/strict';
import fs from 'node:fs';
import test from 'node:test';

const read = (file) => fs.readFileSync(new URL(file, import.meta.url), 'utf8');
const {
  legacyScreen,
  legacyScreens,
  legacyTab,
  legacyTabs,
  movedSections,
  splitScreenTarget,
} = await import('./legacy-screens.ts');

/** The locked map, old id → new target. */
const MAP = {
  credits: 'charts#credits',
  // Beta 55: no Reliability tab; its card is on Overview (Andrew, Oct 6; 1.62: in the side slot).
  target: 'overview#overview-reliability',
  reliability: 'overview#overview-reliability',
  test: 'now',
  switch: 'now#controls',
  results: 'history',
  rules: 'rule',
  // 1.62 polish: the old Models hub's links are Now's Go to card.
  'optimizer-tools': 'now#manage',
  // Beta 58: Pair tests went; pairs this Mac served stay in Model history.
  pairs: 'history',
  darkbloom: 'this-mac#darkbloom',
  hardware: 'this-mac#hardware',
  energy: 'this-mac#energy',
  throughput: 'activity#throughput',
  sessions: 'activity#sessions',
  workload: 'activity#workload',
  traffic: 'network#traffic',
  // 1.63: reputation shows once, on Analysis › Activity; the fleet is a row on Network.
  reputation: 'activity#reputation',
  fleet: 'network#fleet',
  // 1.63: Demand and Network are one tab (Andrew, Oct 19).
  demand: 'network',
  access: 'settings#phone',
  guide: 'help#guide',
  support: 'help#feedback',
  plan: 'help#about',
  community: 'help#feedback',
};

test('every old screen id maps to its new home, and nothing else is in the map', () => {
  assert.deepEqual({ ...legacyScreens }, MAP);
  for (const [old, target] of Object.entries(MAP))
    assert.equal(legacyScreen(old), target, old);
});

test('Reliability stays on the home for 1.62: its card link and the old ids open it there', () => {
  // The card stays on My Macs in Full view (1.62, Andrew's pick: under Your Macs on a Mac, last
  // on a phone), so its links and the old ids still open it there.
  assert.equal(
    Object.hasOwn(movedSections, 'overview#overview-reliability'),
    false,
  );
  assert.equal(
    legacyScreen('overview#overview-reliability'),
    'overview#overview-reliability',
  );
  assert.equal(legacyScreen('reliability'), 'overview#overview-reliability');
  assert.equal(legacyScreen('target'), 'overview#overview-reliability');
  assert.equal(legacyScreen('overview'), 'overview');
  assert.equal(legacyScreen('overview#credits'), 'overview#credits');
});

test('current ids and unknown ids pass through; prototype names are not entries', () => {
  for (const id of [
    'overview',
    'charts',
    'now',
    'history',
    'rule',
    'machines',
    'tools',
    'this-mac',
    'activity',
    'network',
    'why',
    'help',
    'settings',
    'diagnostics',
    'processes',
    'sources',
  ])
    assert.equal(legacyScreen(id), id, id);
  assert.equal(legacyScreen('nonsense'), 'nonsense');
  assert.equal(legacyScreen(''), '');
  assert.equal(legacyScreen(null), null);
  assert.equal(legacyScreen(undefined), null);
  assert.equal(legacyScreen('constructor'), 'constructor');
  assert.equal(legacyScreen('__proto__'), '__proto__');
  assert.equal(legacyTab('constructor'), null);
});

test('a section named by the caller is kept; the map adds one when the screen became a card', () => {
  // The menu bar opens the old Models overview at the nudge key: Now, same section.
  assert.equal(legacyScreen('test#nudge-key'), 'now#nudge-key');
  // Model controls became a card on Now.
  assert.equal(legacyScreen('switch'), 'now#controls');
  assert.equal(legacyScreen('switch#slots'), 'now#slots');
  assert.equal(legacyScreen('now#controls'), 'now#controls');
  assert.equal(legacyScreen('credits#'), 'charts#credits');
  assert.deepEqual(splitScreenTarget('charts#credits'), {
    screen: 'charts',
    section: 'credits',
  });
  assert.deepEqual(splitScreenTarget('charts'), {
    screen: 'charts',
    section: null,
  });
  assert.deepEqual(splitScreenTarget('charts#'), {
    screen: 'charts',
    section: null,
  });
});

test('selectTab keys from earlier builds open the right screen', () => {
  assert.deepEqual(
    { ...legacyTabs },
    {
      mac: 'overview',
      optimizer: 'now',
      network: 'network',
      community: 'help',
      workload: 'activity',
      more: 'tools',
    },
  );
  for (const [key, screen] of Object.entries(legacyTabs))
    assert.equal(legacyTab(key), screen);
  assert.equal(legacyTab('settings'), null);
});

test('Mac notifications: the allow-list is overview, now, demand; test still opens Now', () => {
  const relay = read('../native/NotificationRelay.swift');
  assert.match(
    relay,
    /let bloomNotificationScreens=\["overview","now","demand"\]/,
  );
  assert.match(relay, /let bloomLegacyNotificationScreens=\["test":"now"\]/);
  assert.match(
    relay,
    /func bloomNotificationScreen\(_ value:String\)->String\? \{/,
  );
  // A queued item of any age lands on an allow-listed screen (Now by default).
  assert.match(
    relay,
    /self\.screen=bloomNotificationScreen\(screen\) \?\? "now"/,
  );
  assert.match(relay, /let screen=bloomNotificationScreen\(screen\),/);
  assert.doesNotMatch(relay, /let bloomNotificationScreens=\[[^\]]*"test"/);
  const app = read('../native/App.swift');
  // A clicked notification (queued before the update too) opens through the same map.
  assert.match(
    app,
    /guard !quitting,let screen=bloomNotificationScreen\(screen\) else\{return\}/,
  );
  // The menu bar's Test my Mac names the new screen.
  assert.match(app, /openScreen\("now",section:"nudge-key"\)/);
  assert.match(app, /userInfo=\["screen":"now"\]/);
  assert.doesNotMatch(app, /openScreen\("test"|"screen":"test"/);
  // Peer links on other Macs keep working: ?screen=overview is unchanged.
  assert.match(app, /url\.query == "screen=overview"/);
});

test('the collector sends now; web push and the worker accept now and map test to it', () => {
  const alerts = read('../native/alerts.py');
  assert.match(alerts, /screen='now',\n\s+phone_body=None/);
  assert.match(
    alerts,
    /def enqueue_notice\(self, account, event_id, title, body, screen='now'/,
  );
  assert.match(
    alerts,
    /screen = screen_for\(screen\)\n\s+screen = screen if screen in SCREENS else 'now'/,
  );
  assert.doesNotMatch(alerts, /screen='test'|else 'test'/);
  const push = read('../native/web_push.py');
  assert.match(push, /^SCREENS = \('overview', 'now', 'demand'\)/m);
  assert.match(push, /^LEGACY_SCREENS = \{'test': 'now'\}/m);
  assert.match(
    push,
    /screen_for\(item\['payload'\]\.get\('screen', 'now'\)\) not in SCREENS/,
  );
  const worker = read('../public/push-sw.js');
  assert.match(worker, /const SCREENS = \['overview', 'now', 'demand'\];/);
  assert.match(
    worker,
    /value === 'test' \? 'now' : SCREENS\.includes\(value\) \? value : 'now'/,
  );
  // The Guardian and demand alerts still name screens on the list.
  for (const file of [
    '../native/guardian_power.py',
    '../native/guardian_release_guard.py',
    '../native/guardian_heartbeat.py',
    '../native/collector.py',
  ])
    for (const m of read(file).matchAll(/screen='([a-z-]+)'/g))
      assert.ok(
        ['overview', 'now', 'demand'].includes(m[1]),
        `${file}: ${m[0]}`,
      );
});

test('Notifications moved to More › Settings: the old now#notifications link opens them there (pass 2)', () => {
  assert.equal(movedSections['now#notifications'], 'settings#notifications');
  assert.equal(legacyScreen('now#notifications'), 'settings#notifications');
  // Now's other cards stay where they are.
  assert.equal(legacyScreen('now#controls'), 'now#controls');
  assert.equal(legacyScreen('now'), 'now');
});
