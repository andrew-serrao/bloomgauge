import assert from 'node:assert/strict';
import test from 'node:test';
import { registerHooks } from 'node:module';

// Node's test runner needs the bundler's extensionless TS resolution.
registerHooks({
  resolve(specifier, context, next) {
    return next(
      specifier === './optimizer-manager' ? `${specifier}.ts` : specifier,
      context,
    );
  },
});
const {
  KINDS,
  KIND_LABELS,
  LIMITS,
  applyChanges,
  channelsOf,
  channelsText,
  checkAmount,
  checkCents,
  checkClock,
  checkMinutes,
  earningsHint,
  kindDetail,
  macStatus,
  mergeSettings,
  minutesText,
  noPhoneLine,
  powerAbout,
  powerHint,
  quietHoursDetail,
  readNotifications,
  settingsSummary,
  shownKinds,
} = await import('./notification-settings.ts');

const settings = () => ({
  kinds: {
    earningsHigh: { mac: true, phone: true },
    switchConsidered: { mac: true, phone: true },
    modelSwitched: { mac: true, phone: true },
    problems: { mac: true, phone: true },
    demandSpike: { mac: false, phone: false },
    networkNews: { mac: false, phone: false },
    tinyRequests: { mac: true, phone: false },
    networkLow: { mac: true, phone: true },
  },
  earnings: { usdPerHour: 0.3, minutes: 30 },
  quietHours: { enabled: false, start: '22:00', end: '07:00' },
  phoneAmounts: true,
});
/** Quiet hours the owner turned on (the suggested 22:00–07:00); off by default. */
const quietOn = (base = settings()) => {
  base.quietHours.enabled = true;
  return base;
};
const QUIET_OFF = 'Off · alerts come right away';
const mac = {
  available: true,
  permission: 'granted',
  lastPolledAt: 1_790_600_000,
  lastDeliveredAt: null,
  pending: 0,
};
const response = (extra = {}) => ({
  settings: settings(),
  defaults: settings(),
  limits: LIMITS,
  mac,
  phone: { supported: true, subscriptionCount: 0 },
  earningsNow: { usdPerHour: 0.21, minutes: 30, coverage: 1 },
  recent: [
    {
      kind: 'earningsHigh',
      at: 1_790_600_000,
      title: 'Earnings running high',
      channels: ['mac', 'phone'],
    },
  ],
  ...extra,
});

test('reads the contract response and keeps only what the card uses', () => {
  const view = readNotifications(response());
  assert.deepEqual(view.settings, settings());
  assert.deepEqual(view.limits, LIMITS);
  assert.equal(view.mac.permission, 'granted');
  assert.equal(view.earningsNow.usdPerHour, 0.21);
  assert.equal(view.recent.length, 1);
  assert.equal(view.phones, 0);
  assert.equal('phone' in view, false);
  assert.equal(readNotifications(response({ phone: null })).phones, null);
});

test('missing settings or Mac status is unreadable; extras fall back', () => {
  assert.equal(readNotifications(null), null);
  assert.equal(readNotifications(response({ settings: undefined })), null);
  assert.equal(readNotifications(response({ mac: null })), null);
  const partial = settings();
  delete partial.kinds.networkNews;
  assert.equal(readNotifications(response({ settings: partial })), null);
  const view = readNotifications(
    response({
      limits: { usdPerHour: { min: 1, max: 0, step: 1 } },
      mac: { available: false, permission: 'maybe' },
      earningsNow: { usdPerHour: 'x', minutes: 30, coverage: 1 },
      recent: [
        { kind: 'x', at: 'soon', title: 'x', channels: [] },
        5,
        {
          kind: 'problems',
          at: 1,
          title: 'No work',
          channels: ['email', 'phone'],
        },
      ],
    }),
  );
  assert.deepEqual(view.limits, LIMITS);
  assert.equal(view.mac.permission, 'unknown');
  assert.equal(view.mac.lastDeliveredAt, null);
  assert.equal(view.earningsNow, null);
  assert.deepEqual(view.recent, [
    { kind: 'problems', at: 1, title: 'No work', channels: ['phone'] },
  ]);
  assert.equal(
    readNotifications(response({ earningsNow: null })).earningsNow,
    null,
  );
});

test('a partial save changes only what it names', () => {
  const before = settings();
  const after = mergeSettings(before, {
    kinds: { demandSpike: { phone: true } },
    earnings: { minutes: 45 },
  });
  assert.deepEqual(after.kinds.demandSpike, { mac: false, phone: true });
  assert.deepEqual(after.kinds.earningsHigh, before.kinds.earningsHigh);
  assert.deepEqual(after.earnings, { usdPerHour: 0.3, minutes: 45 });
  assert.deepEqual(after.quietHours, before.quietHours);
  assert.deepEqual(before, settings(), 'the input is not changed');
  const quiet = mergeSettings(before, {
    quietHours: { enabled: true, start: undefined },
    phoneAmounts: true,
  });
  assert.deepEqual(quiet.quietHours, {
    enabled: true,
    start: '22:00',
    end: '07:00',
  });
  assert.equal(quiet.phoneAmounts, true);
});

test('saves still on their way apply in order', () => {
  const out = applyChanges(settings(), [
    { kinds: { problems: { phone: false } } },
    { kinds: { problems: { phone: true, mac: false } } },
    { earnings: { usdPerHour: 0.5 } },
  ]);
  assert.deepEqual(out.kinds.problems, { mac: false, phone: true });
  assert.equal(out.earnings.usdPerHour, 0.5);
  assert.deepEqual(applyChanges(settings(), []), settings());
});

test('hourly amounts: $0.01 to $10, whole cents', () => {
  assert.deepEqual(checkAmount('0.30', LIMITS.usdPerHour), {
    ok: true,
    value: 0.3,
  });
  assert.deepEqual(checkAmount('10', LIMITS.usdPerHour), {
    ok: true,
    value: 10,
  });
  assert.equal(checkAmount('0.01', LIMITS.usdPerHour).ok, true);
  for (const bad of ['', ' ', '0', '10.01', '-1', 'abc', 'Infinity'])
    assert.equal(
      checkAmount(bad, LIMITS.usdPerHour).error,
      'Choose an amount from $0.01 to $10.00 an hour.',
      bad,
    );
  assert.equal(
    checkAmount('0.305', LIMITS.usdPerHour).error,
    'Use at most 2 decimals, like 0.30.',
  );
});

// Pass 2: every rate is ¢/h, so the threshold is typed in cents; the Mac still stores dollars.
test('hourly amounts in cents: 1¢ to 1000¢, whole cents, saved as dollars', () => {
  assert.deepEqual(checkCents('30', LIMITS.usdPerHour), {
    ok: true,
    value: 0.3,
  });
  assert.deepEqual(checkCents('1000', LIMITS.usdPerHour), {
    ok: true,
    value: 10,
  });
  assert.deepEqual(checkCents('1', LIMITS.usdPerHour), {
    ok: true,
    value: 0.01,
  });
  for (const bad of ['', ' ', '0', '1001', '-1', 'abc', 'Infinity'])
    assert.equal(
      checkCents(bad, LIMITS.usdPerHour).error,
      'Choose 1¢ to 1000¢ an hour.',
      bad,
    );
  assert.equal(
    checkCents('30.5', LIMITS.usdPerHour).error,
    'Use whole cents, like 30.',
  );
});

test('minutes: whole, in range, in steps of 5', () => {
  assert.deepEqual(checkMinutes('30', LIMITS.minutes), { ok: true, value: 30 });
  assert.equal(checkMinutes('10', LIMITS.minutes).ok, true);
  assert.equal(checkMinutes('240', LIMITS.minutes).ok, true);
  for (const bad of ['', '5', '245', '32', '30.5', 'x'])
    assert.equal(
      checkMinutes(bad, LIMITS.minutes).error,
      'Choose 10 to 240 minutes, in steps of 5.',
      bad,
    );
});

test('quiet hours use 24-hour HH:MM', () => {
  assert.deepEqual(checkClock('22:00'), { ok: true, value: '22:00' });
  assert.deepEqual(checkClock('07:05:00'), { ok: true, value: '07:05' });
  assert.equal(checkClock('00:00').ok, true);
  assert.equal(checkClock('23:59').ok, true);
  for (const bad of ['', '24:00', '7:00', '12:60', '22:00:30', 'noon'])
    assert.equal(checkClock(bad).ok, false, bad);
});

test('plain-language lines', () => {
  assert.equal(minutesText(30), '30 minutes');
  assert.equal(minutesText(60), '1 hour');
  assert.equal(minutesText(90), '90 minutes');
  assert.equal(minutesText(240), '4 hours');
  assert.equal(
    kindDetail('earningsHigh', settings()),
    '30¢/h or more for 30 minutes',
  );
  // A few words under each alert (Andrew, Oct 8: fewer words).
  for (const kind of [...KINDS, 'power', 'offline'])
    for (const s of [settings(), quietOn()])
      assert.ok(kindDetail(kind, s).split(/\s+/).length <= 8, kind);
  assert.equal(
    earningsHint({ usdPerHour: 0.21, minutes: 30, coverage: 1 }),
    'Last 30 min: 21¢/h',
  );
  assert.equal(
    earningsHint({ usdPerHour: 0.061, minutes: 30, coverage: 0.4 }),
    'Last 30 min: 6.1¢/h, from 12 min of data',
  );
  assert.equal(
    earningsHint({ usdPerHour: null, minutes: 30, coverage: 0 }),
    null,
  );
  assert.equal(earningsHint(null), null);
  assert.equal(channelsText(['mac', 'phone']), 'Mac and phone');
  assert.equal(channelsText(['phone']), 'Phone');
  assert.equal(channelsText([]), '');
});

test('the summary counts alerts, channels and quiet hours', () => {
  assert.equal(settingsSummary(settings()), '6 of 8 on · Mac and phone');
  const s = settings();
  for (const kind of KINDS) s.kinds[kind] = { mac: false, phone: false };
  assert.equal(settingsSummary(s), 'All off');
  s.kinds.problems.phone = true;
  s.quietHours.enabled = true;
  assert.equal(
    settingsSummary(s),
    '1 of 8 on · Phone only · quiet 22:00–07:00',
  );
  s.quietHours.end = '22:00';
  assert.equal(settingsSummary(s), '1 of 8 on · Phone only');
});

test('quiet hours are off by default: alerts come right away', () => {
  // Andrew, Sep 30: the phone's own Focus or Sleep mode handles nights.
  const s = readNotifications(response()).settings;
  assert.equal(s.quietHours.enabled, false);
  assert.equal(quietHoursDetail(s), QUIET_OFF);
  assert.doesNotMatch(QUIET_OFF, /alarm/i);
  assert.equal(
    kindDetail('problems', s),
    'No work, no model loaded, or a recovery',
  );
  assert.equal(settingsSummary(s), '6 of 8 on · Mac and phone');
  // Equal start and end holds nothing (notify_settings.quiet_now): it reads off too.
  const same = quietOn();
  same.quietHours.end = same.quietHours.start;
  assert.equal(quietHoursDetail(same), QUIET_OFF);
  // The owner can still turn a window on; it is shown and named.
  const on = mergeSettings(s, {
    quietHours: { enabled: true, start: '23:00', end: '06:30' },
  });
  assert.equal(quietHoursDetail(on), 'Alerts wait, except problems');
  // The quiet hours line names what comes through; the alert's own line stays short.
  assert.equal(
    kindDetail('problems', on),
    'No work, no model loaded, or a recovery',
  );
  assert.equal(
    settingsSummary(on),
    '6 of 8 on · Mac and phone · quiet 23:00–06:30',
  );
  // Turned off again: back to right away.
  assert.equal(
    quietHoursDetail(mergeSettings(on, { quietHours: { enabled: false } })),
    QUIET_OFF,
  );
});

test('Mac status: closed app, denied permission, first use, ready', () => {
  assert.deepEqual(macStatus({ ...mac, available: false }, false), {
    text: 'Starts when BloomGauge is open on this Mac.',
    problem: false,
  });
  assert.match(
    macStatus({ ...mac, available: false }, true).text,
    /open on your Mac\.$/,
  );
  assert.deepEqual(macStatus({ ...mac, permission: 'denied' }, false), {
    text: 'Mac notifications are off in System Settings → Notifications → BloomGauge.',
    problem: true,
  });
  assert.match(
    macStatus({ ...mac, permission: 'notDetermined' }, false).text,
    /asks you to allow/,
  );
  assert.equal(macStatus(mac, false).problem, false);
});

// Power and sleep alerts exist only in builds with native/guardian_power.py.
const withPower = () => {
  const s = settings();
  s.kinds.power = { mac: true, phone: true };
  return s;
};
const power = {
  source: 'battery',
  percent: 85,
  runway: 'about 1 h 40 min',
  runwayMinutes: 100,
  lid: 'open',
  hints: [
    { id: 'restart', text: 'After a restart, this Mac waits for your login.' },
    { id: 'bad', text: '' },
    'x',
  ],
};

test('power: shown only where the build has it, with its line and hints', () => {
  const plain = readNotifications(response());
  assert.equal(plain.power, null);
  assert.deepEqual(shownKinds(plain.settings), [...KINDS]);
  assert.equal('power' in plain.settings.kinds, false);
  const view = readNotifications(response({ settings: withPower(), power }));
  assert.deepEqual(shownKinds(view.settings), [...KINDS, 'power']);
  assert.deepEqual(view.settings.kinds.power, { mac: true, phone: true });
  assert.deepEqual(view.power, {
    source: 'battery',
    percent: 85,
    runway: 'about 1 h 40 min',
    hints: [
      {
        id: 'restart',
        text: 'After a restart, this Mac waits for your login.',
      },
    ],
  });
  const broken = withPower();
  broken.kinds.power = { mac: 'yes', phone: true };
  assert.equal(readNotifications(response({ settings: broken })), null);
  assert.equal(
    readNotifications(response({ power: { source: 'moon', hints: 3 } })).power
      .source,
    null,
  );
  assert.deepEqual(channelsOf(plain.settings, 'power'), {
    mac: false,
    phone: false,
  });
});

test('power: switches save, count in the summary and read in plain words', () => {
  const after = mergeSettings(withPower(), {
    kinds: { power: { phone: false } },
  });
  assert.deepEqual(after.kinds.power, { mac: true, phone: false });
  // A build without power ignores a change to it.
  assert.equal(
    'power' in
      mergeSettings(settings(), { kinds: { power: { mac: true } } }).kinds,
    false,
  );
  assert.equal(settingsSummary(withPower()), '7 of 9 on · Mac and phone');
  assert.equal(kindDetail('power', withPower()), 'On battery: 2 min, 30%, 15%');
  // The row shows the live state; when it alerts sits behind its ⓘ (powerAbout).
  assert.doesNotMatch(powerAbout(withPower()), /quiet hours/);
  assert.match(powerAbout(withPower()), /2 minutes, then at 30% and 15%/);
  assert.match(
    powerAbout(quietOn(withPower())),
    /They come through quiet hours\.$/,
  );
  assert.equal(
    powerHint(power),
    'Now: on battery · 85% · about 1 h 40 min until it sleeps',
  );
  assert.equal(
    powerHint({ ...power, source: 'draining', runway: null }),
    'Now: battery draining on power · 85%',
  );
  assert.equal(
    powerHint({ ...power, source: 'ac', percent: 100 }),
    'Now: on power, battery 100%',
  );
  assert.equal(
    powerHint({ ...power, source: 'ac', percent: null }),
    'Now: on power',
  );
  assert.equal(powerHint({ ...power, source: 'ups' }), 'Now: on UPS power');
  assert.equal(powerHint({ ...power, source: null }), null);
  assert.equal(powerHint(null), null);
});

test('the quiet hours line names the alerts that still come through', () => {
  const s = quietOn(withPower());
  assert.equal(
    quietHoursDetail(s),
    'Alerts wait, except problems and battery warnings',
  );
  s.kinds.power = { mac: false, phone: false }; // e.g. alerts were off before the update
  assert.equal(quietHoursDetail(s), 'Alerts wait, except problems');
  s.kinds.problems = { mac: false, phone: false };
  assert.equal(quietHoursDetail(s), 'Alerts wait until they end');
  s.kinds.power = { mac: true, phone: false };
  assert.equal(quietHoursDetail(s), 'Alerts wait, except battery warnings');
  // A build without power alerts.
  assert.equal(quietHoursDetail(quietOn()), 'Alerts wait, except problems');
});

// Offline notices exist only in builds with Guardian's check-ins (native/guardian_heartbeat.py,
// turned on in the "Tell me if this Mac goes offline" card).
const withOffline = (base = settings()) => {
  base.kinds.offline = { mac: true, phone: true };
  return base;
};

test('offline notices: shown only where the build has them, last, in plain words', () => {
  const plain = readNotifications(response());
  assert.equal('offline' in plain.settings.kinds, false);
  assert.deepEqual(shownKinds(plain.settings), [...KINDS]);
  assert.deepEqual(channelsOf(plain.settings, 'offline'), {
    mac: false,
    phone: false,
  });
  const view = readNotifications(response({ settings: withOffline() }));
  assert.deepEqual(view.settings.kinds.offline, { mac: true, phone: true });
  assert.deepEqual(shownKinds(view.settings), [...KINDS, 'offline']);
  const both = readNotifications(
    response({ settings: withOffline(withPower()) }),
  );
  assert.deepEqual(shownKinds(both.settings), [...KINDS, 'power', 'offline']);
  const broken = withOffline();
  broken.kinds.offline = { mac: true };
  assert.equal(readNotifications(response({ settings: broken })), null);
  assert.equal(KIND_LABELS.offline, 'Offline notices');
  assert.equal(
    kindDetail('offline', view.settings),
    'Offline (phone only) and back. Turn on below.',
  );
  for (const text of [
    KIND_LABELS.offline,
    kindDetail('offline', view.settings),
  ])
    assert.doesNotMatch(text, /alarm|alert/i);
});

test('offline notices: switches save, count in the summary and wait for quiet hours', () => {
  const after = mergeSettings(withOffline(), {
    kinds: { offline: { phone: false } },
  });
  assert.deepEqual(after.kinds.offline, { mac: true, phone: false });
  assert.deepEqual(
    applyChanges(withOffline(), [
      { kinds: { offline: { phone: false } } },
      { kinds: { offline: { mac: false } } },
    ]).kinds.offline,
    { mac: false, phone: false },
  );
  // A build without offline notices ignores a change to them.
  assert.equal(
    'offline' in
      mergeSettings(settings(), { kinds: { offline: { phone: true } } }).kinds,
    false,
  );
  assert.equal(settingsSummary(withOffline()), '7 of 9 on · Mac and phone');
  assert.equal(
    settingsSummary(withOffline(withPower())),
    '8 of 10 on · Mac and phone',
  );
  const s = withOffline();
  for (const kind of KINDS) s.kinds[kind] = { mac: false, phone: false };
  s.kinds.offline = { mac: false, phone: false };
  assert.equal(settingsSummary(s), 'All off');
  s.kinds.offline = { mac: false, phone: true };
  s.quietHours.enabled = true;
  assert.equal(
    settingsSummary(s),
    '1 of 9 on · Phone only · quiet 22:00–07:00',
  );
  // Not urgent: they wait like ordinary alerts, so the quiet hours line never names them.
  assert.equal(quietHoursDetail(s), 'Alerts wait until they end');
  assert.equal(
    quietHoursDetail(quietOn(withOffline())),
    'Alerts wait, except problems',
  );
  assert.equal(
    quietHoursDetail(quietOn(withOffline(withPower()))),
    'Alerts wait, except problems and battery warnings',
  );
});

test('the no-phone line: no phone set up, and a shown alert wants one', () => {
  const line = 'No phone set up yet · enable it below.';
  assert.equal(noPhoneLine(settings(), 0), line);
  assert.equal(noPhoneLine(settings(), 1), null);
  assert.equal(noPhoneLine(settings(), null), null); // unknown: say nothing
  const s = settings();
  for (const kind of KINDS) s.kinds[kind] = { mac: true, phone: false };
  assert.equal(noPhoneLine(s, 0), null);
  // Offline notices reach only a phone: Phone on for them is enough.
  withOffline(s);
  assert.equal(noPhoneLine(s, 0), line);
  s.kinds.offline.phone = false;
  assert.equal(noPhoneLine(s, 0), null);
});
