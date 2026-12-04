import test from 'node:test';
import assert from 'node:assert/strict';
import {
  SNOOZE_CHOICES,
  STATE_WORDS,
  TEXT,
  cardShown,
  developmentLine,
  enableBlocker,
  explainText,
  graceLabel,
  historyTitle,
  idLine,
  incidentLine,
  nextMisses,
  notLiveLine,
  pauseLine,
  pauseMenu,
  phoneOffLine,
  pollMs,
  problemLine,
  quietRange,
  quietSwitchUsable,
  quietText,
  readAlarm,
  readReply,
  resumeLine,
  statusLine,
  testBlocked,
  testLine,
} from './guardian-outside-alarm.ts';

// Fixed, locale-free clocks: a moment is "@<seconds>"; a time of day reads like the card's
// 12-hour clock ("10 PM", "7:30 AM"), and a moment's minutes after midnight count from 0 s.
const clock = (at) => `@${at}`;
const day = {
  label: (m) => {
    const h = Math.floor(m / 60);
    const min = m % 60;
    return `${h % 12 || 12}${min ? `:${String(min).padStart(2, '0')}` : ''} ${h < 12 ? 'AM' : 'PM'}`;
  },
  minutes: (at) => Math.floor(at / 60) % 1440,
};
const at = (h, m = 0) => (h * 60 + m) * 60; // seconds after midnight, day 0

// The shape of guardian_heartbeat.OutsideAlarm.status() (test_guardian_heartbeat checks its keys).
const view = (over = {}) => ({
  available: true,
  remote: false,
  enabled: true,
  phase: 'on',
  phoneReady: true,
  phones: 2,
  phoneSwitch: true,
  state: 'earning',
  expectWithinSec: 330,
  armed: true,
  lastCheckInAt: 1000,
  alertAt: 2230,
  nextCheckInAt: 1300,
  settings: {
    graceSec: 900,
    duringQuiet: false,
    lidAlert: true,
    snoozeUntil: null,
  },
  graces: [600, 900, 1800, 3600],
  quietHours: { enabled: true, start: '22:00', end: '07:00', usable: true },
  sealed: { phones: 2, expiresAt: 80000 },
  problem: null,
  deletion: {
    pending: false,
    nextAttemptAt: null,
    paused: false,
    deletedAt: null,
  },
  test: null,
  incidents: [],
  resumeBy: null,
  alarmId: '3f9c0d6e',
  privacyUrl: 'https://bloomgauge.io/privacy',
  host: 'bloomformac.com',
  ...over,
});
const read = (over) => readAlarm(view(over));
const settings = (over = {}) => ({
  graceSec: 900,
  duringQuiet: false,
  lidAlert: true,
  snoozeUntil: null,
  ...over,
});
const off = {
  enabled: false,
  phase: 'off',
  alarmId: null,
  lastCheckInAt: null,
};
const baseTest = {
  pending: false,
  requestedAt: 10,
  at: 12,
  phones: 2,
  delivered: 2,
  refused: 0,
  reason: null,
  retryAt: null,
  error: null,
};

test('the status reads when it fits the contract, and not otherwise', () => {
  const value = readAlarm(view());
  assert.equal(value?.phase, 'on');
  assert.equal(value?.settings.graceSec, 900);
  assert.equal(value?.settings.duringQuiet, false);
  assert.equal(value?.phoneSwitch, true);
  assert.equal(value?.alarmId, '3f9c0d6e');
  assert.equal(read({ phoneSwitch: false })?.phoneSwitch, false);
  assert.equal(readAlarm({ ...view(), available: false }), null);
  assert.equal(read({ phase: 'sideways' }), null);
  assert.equal(read({ privacyUrl: 'http://bloomgauge.io/privacy' }), null);
  assert.equal(read({ settings: { graceSec: 900 } }), null);
  assert.equal(read({ incidents: [{ id: 5 }] }), null);
  assert.equal(read({ test: { pending: 'yes' } }), null);
  assert.equal(read({ problem: { code: 'x' } }), null);
  assert.equal(readAlarm(null), null);
  const incident = {
    id: 'a1b2c3d4e5f60718',
    state: 'resolved',
    silentSince: 100,
    resolvedAt: 900,
    alertedAt: 400,
    note: null,
  };
  assert.deepEqual(read({ incidents: [incident] })?.incidents, [incident]);
});

test('the contract: duringQuiet replaces quietHold, and phoneSwitch is required', () => {
  // A Mac from before the offline notice pass (quietHold, no phoneSwitch) doesn't fit.
  const { duringQuiet, ...older } = settings();
  assert.equal(read({ settings: { ...older, quietHold: false } }), null);
  assert.equal(read({ settings: settings({ duringQuiet: 'no' }) }), null);
  const { phoneSwitch, ...noSwitch } = view();
  assert.equal(readAlarm(noSwitch), null);
  assert.equal(read({ phoneSwitch: 1 }), null);
  assert.equal(
    read({ settings: settings({ duringQuiet: true }) })?.settings.duringQuiet,
    true,
  );
  // The new problem codes read like any other; the card shows their text.
  for (const code of ['switch', 'unavailable'])
    assert.equal(
      read({ problem: { code, text: 'Words.', retryAt: null } })?.problem?.code,
      code,
    );
});

test('the card shows wherever the build has offline notices, even before a phone is set up', () => {
  assert.equal(cardShown(read({ ...off, phoneReady: false, phones: 0 })), true);
  assert.equal(cardShown(read(off)), true);
  assert.equal(cardShown(read({ phoneReady: false, phones: 0 })), true);
  const deleting = {
    pending: true,
    nextAttemptAt: 5000,
    paused: false,
    deletedAt: null,
  };
  assert.equal(
    cardShown(
      read({
        ...off,
        phase: 'turning-off',
        phoneReady: false,
        deletion: deleting,
      }),
    ),
    true,
  );
  assert.equal(cardShown(null), false);
});

test('status lines', () => {
  assert.equal(
    statusLine(read(), clock),
    'Offline notices are on · Last check-in @1000 · If silent, phone notified at ~@2230',
  );
  assert.equal(
    statusLine(
      read({
        armed: false,
        alertAt: null,
        state: 'paused',
        expectWithinSec: null,
      }),
      clock,
    ),
    'Offline notices are on · Last check-in @1000 · Paused · Mac paused on purpose',
  );
  assert.equal(
    statusLine(read({ armed: false, alertAt: null, state: 'updating' }), clock),
    'Offline notices are on · Last check-in @1000 · Paused while updating',
  );
  assert.match(
    statusLine(
      read({ armed: false, alertAt: null, state: 'sleeping-soon' }),
      clock,
    ),
    /Paused · Mac going to sleep on purpose/,
  );
  // 58 copy cut: the phone count is no longer on the status line.
  assert.doesNotMatch(
    statusLine(read({ sealed: { phones: 1, expiresAt: null } }), clock),
    /Notifications go to/,
  );
  assert.equal(
    statusLine(read({ phase: 'starting', lastCheckInAt: null }), clock),
    'Turning on…',
  );
  const gone = { enabled: false, alarmId: null };
  assert.equal(
    statusLine(
      read({
        ...gone,
        phase: 'turning-off',
        deletion: {
          pending: true,
          nextAttemptAt: 60,
          paused: false,
          deletedAt: null,
        },
      }),
      clock,
    ),
    'Deletion not confirmed · retrying at @60.',
  );
  assert.equal(
    statusLine(
      read({
        ...gone,
        phase: 'turning-off',
        deletion: {
          pending: true,
          nextAttemptAt: null,
          paused: false,
          deletedAt: null,
        },
      }),
      clock,
    ),
    'Turning off…',
  );
  assert.match(
    statusLine(
      read({
        ...gone,
        phase: 'turning-off',
        deletion: {
          pending: true,
          nextAttemptAt: null,
          paused: true,
          deletedAt: null,
        },
      }),
      clock,
    ),
    /use Retry now\.$/,
  );
  assert.equal(
    statusLine(
      read({
        ...gone,
        phase: 'off',
        deletion: {
          pending: false,
          nextAttemptAt: null,
          paused: false,
          deletedAt: 77,
        },
      }),
      clock,
    ),
    'Off · check-ins deleted at @77.',
  );
  assert.equal(statusLine(read({ ...gone, phase: 'off' }), clock), '');
});

test('nothing sealed for a phone: the status line promises no notification', () => {
  // Phone off for Offline notices: this Mac seals nothing, the card's own line says why.
  const switchedOff = read({
    phoneSwitch: false,
    sealed: { phones: 0, expiresAt: null },
  });
  assert.equal(
    statusLine(switchedOff, clock),
    'Offline notices are on · Last check-in @1000',
  );
  assert.equal(phoneOffLine(switchedOff), TEXT.phoneOff);
  assert.equal(
    phoneOffLine(switchedOff),
    'Turn on Phone for Offline notices above.',
  );
  // No phone can receive (the problem line says so): no promise, no "0 phones".
  const none = read({
    phoneReady: false,
    phones: 0,
    sealed: { phones: 0, expiresAt: null },
  });
  assert.equal(
    statusLine(none, clock),
    'Offline notices are on · Last check-in @1000',
  );
  assert.equal(phoneOffLine(none), null);
  // Quiet on purpose still says so.
  assert.equal(
    statusLine(
      read({
        phoneSwitch: false,
        armed: false,
        alertAt: null,
        state: 'paused',
      }),
      clock,
    ),
    'Offline notices are on · Last check-in @1000 · Paused · Mac paused on purpose',
  );
  // Off, the switch shows only as the Turn on blocker.
  assert.equal(phoneOffLine(read({ ...off, phoneSwitch: false })), null);
});

test('with quiet hours off (the default) a notice due at night comes when due', () => {
  // Andrew, Sep 30: nothing waits unless the owner turned quiet hours on.
  const off = { enabled: false, start: '22:00', end: '07:00', usable: false };
  for (const alertAt of [at(23, 20), at(3), at(6, 59)])
    assert.doesNotMatch(
      statusLine(read({ alertAt, quietHours: off }), clock, day),
      /quiet hours/,
    );
  assert.match(
    statusLine(read({ alertAt: at(23, 20), quietHours: off }), clock, day),
    /notified at ~@84000$/,
  );
  assert.equal(
    quietText(read({ quietHours: off }), day),
    'Quiet hours are off.',
  );
  assert.equal(quietSwitchUsable(read({ quietHours: off })), false);
});

test('a notice due in quiet hours says it waits for their end', () => {
  const night = read({ alertAt: at(23, 20) });
  assert.equal(
    statusLine(night, clock, day),
    'Offline notices are on · Last check-in @1000 · If silent, phone notified at ~7 AM (quiet hours end)',
  );
  // Without the day clock (or outside quiet hours) it gives the time itself.
  assert.match(statusLine(night, clock), /notified at ~@84000$/);
  const noon = read({ alertAt: at(12) });
  assert.match(statusLine(noon, clock, day), /notified at ~@43200$/);
  // Just before the end still waits; at the end it doesn't.
  assert.match(
    statusLine(read({ alertAt: at(6, 59) }), clock, day),
    /notified at ~7 AM \(quiet hours end\)/,
  );
  assert.match(
    statusLine(read({ alertAt: at(7) }), clock, day),
    /notified at ~@25200$/,
  );
  // Also during quiet hours, or quiet hours that can't hold: no wait.
  assert.match(
    statusLine(
      read({ alertAt: at(23, 20), settings: settings({ duringQuiet: true }) }),
      clock,
      day,
    ),
    /notified at ~@84000$/,
  );
  assert.match(
    statusLine(
      read({
        alertAt: at(23, 20),
        quietHours: {
          enabled: true,
          start: '20:00',
          end: '09:00',
          usable: false,
        },
      }),
      clock,
      day,
    ),
    /notified at ~@84000$/,
  );
  // A window within one day (13:00–15:30).
  const afternoon = {
    enabled: true,
    start: '13:00',
    end: '15:30',
    usable: true,
  };
  assert.match(
    statusLine(read({ alertAt: at(14), quietHours: afternoon }), clock, day),
    /notified at ~3:30 PM \(quiet hours end\)/,
  );
  assert.match(
    statusLine(read({ alertAt: at(16), quietHours: afternoon }), clock, day),
    /notified at ~@57600$/,
  );
});

test('the quiet switch: its text in three cases, in the card’s clock format', () => {
  assert.equal(quietRange(read(), day), '10 PM–7 AM');
  assert.equal(
    quietText(read(), day),
    'Off: waits until quiet hours end (10 PM–7 AM).',
  );
  assert.equal(quietSwitchUsable(read()), true);
  // Not "22:00–07:00": the card's formatter decides (a 24-hour one keeps minutes).
  const hours24 = {
    ...day,
    label: (m) =>
      `${String(Math.floor(m / 60)).padStart(2, '0')}:${String(m % 60).padStart(2, '0')}`,
  };
  assert.match(quietText(read(), hours24), /\(22:00–07:00\)/);
  assert.match(
    quietText(
      read({
        quietHours: {
          enabled: true,
          start: '22:30',
          end: '06:45',
          usable: true,
        },
      }),
      day,
    ),
    /\(10:30 PM–6:45 AM\)/,
  );
  const quietOff = read({
    quietHours: { enabled: false, start: '22:00', end: '07:00', usable: false },
  });
  assert.equal(
    quietText(quietOff, day),
    'Quiet hours are off.',
  );
  assert.equal(quietSwitchUsable(quietOff), false);
  const tooLong = read({
    quietHours: { enabled: true, start: '20:00', end: '09:00', usable: false },
  });
  assert.equal(
    quietText(tooLong, day),
    'Quiet hours over 12 hours can’t hold a notice.',
  );
  assert.equal(quietSwitchUsable(tooLong), false);
  // On, but no readable window: they hold nothing, as if off.
  assert.equal(
    quietText(
      read({
        quietHours: { enabled: true, start: null, end: null, usable: false },
      }),
      day,
    ),
    TEXT.quietOff,
  );
  assert.equal(
    quietRange(
      read({
        quietHours: {
          enabled: true,
          start: '25:00',
          end: '07:00',
          usable: false,
        },
      }),
      day,
    ),
    null,
  );
});

test('problems: shown as the Mac words them, once', () => {
  const problem = {
    code: 'unreachable',
    text: 'BloomGauge can’t reach bloomformac.com to check in, so offline notices may not reach you.',
    retryAt: 500,
  };
  assert.equal(
    problemLine(read({ problem }), clock),
    'BloomGauge can’t reach bloomformac.com to check in, so offline notices may not reach you. Retrying at @500.',
  );
  const phones = {
    code: 'phones',
    text: 'Can’t notify your phone: no phone gets BloomGauge notifications now. Turn them on again on your phone.',
    retryAt: null,
  };
  assert.equal(problemLine(read({ problem: phones }), clock), phones.text);
  assert.equal(problemLine(read(), clock), null);
  const unavailable = {
    code: 'unavailable',
    text: 'bloomformac.com doesn’t offer offline notices yet. BloomGauge tries again later.',
    retryAt: 900,
  };
  assert.equal(
    problemLine(read({ problem: unavailable }), clock),
    unavailable.text,
  );
  // "switch": the card's phone-off line says it (pointing at the switch), so not twice.
  const switched = {
    code: 'switch',
    text: 'Phone is off for Offline notices in Notifications, so no notice can reach your phone.',
    retryAt: null,
  };
  const switchedOff = read({ phoneSwitch: false, problem: switched });
  assert.equal(problemLine(switchedOff, clock), null);
  assert.equal(phoneOffLine(switchedOff), TEXT.phoneOff);
  // A late "switch" after Phone was turned back on still shows until the next check-in.
  assert.equal(problemLine(read({ problem: switched }), clock), switched.text);
});

test('pause: the line, the menu and Resume now', () => {
  const paused = read({ settings: settings({ snoozeUntil: 5000 }) });
  assert.equal(pauseLine(paused, 4000, clock), 'Paused until @5000.');
  assert.equal(pauseLine(paused, 6000, clock), null);
  assert.equal(pauseLine(read(), 4000, clock), null);
  assert.deepEqual(pauseMenu(paused, 4000), {
    text: 'Paused',
    choices: [
      ['1h', 'For 1 hour'],
      ['4h', 'For 4 hours'],
      ['8am', 'Until 8 AM'],
      ['off', 'Resume now'],
    ],
  });
  // A pause that ended while the card waited for its next read: back to Pause….
  assert.deepEqual(pauseMenu(paused, 6000), {
    text: 'Pause…',
    choices: [...SNOOZE_CHOICES],
  });
  assert.deepEqual(pauseMenu(read(), 4000).text, 'Pause…');
  assert.equal(TEXT.pauseLabel, 'Pause offline notices');
});

test('test lines', () => {
  assert.equal(testLine(read(), clock), null);
  const withTest = (t, over = {}) => read({ test: t, ...over });
  assert.equal(
    testLine(withTest({ ...baseTest, pending: true, at: null }), clock),
    'Sending test…',
  );
  const staging = 'bloomformac-alarm-staging.andrewsserrao.workers.dev';
  assert.equal(
    testLine(
      withTest({ ...baseTest, pending: true, at: null }, { host: staging }),
      clock,
    ),
    'Sending test…',
  );
  assert.equal(
    testLine(withTest(baseTest), clock),
    'Test sent to 2 phones · check your phone.',
  );
  assert.equal(
    testLine(
      withTest({
        ...baseTest,
        delivered: 1,
        refused: 1,
        reason: 'BadJwtToken',
      }),
      clock,
    ),
    'Test sent to 2 phones; 1 phone’s push service refused it (BadJwtToken) · check your phone.',
  );
  assert.equal(
    testLine(
      withTest({
        ...baseTest,
        delivered: 0,
        refused: 2,
        reason: 'BadJwtToken',
        error: 'x',
      }),
      clock,
    ),
    'Test sent · no phone accepted it (BadJwtToken).',
  );
  assert.equal(
    testLine(withTest({ ...baseTest, at: null, error: 'Wait.' }), clock),
    'Test not sent: Wait.',
  );
  assert.equal(
    testLine(withTest({ ...baseTest, at: null, error: null }), clock),
    null,
  );
  const capped = {
    ...baseTest,
    at: null,
    delivered: 0,
    retryAt: 86400,
    error: 'The website’s daily test limit is reached.',
  };
  assert.equal(
    testLine(withTest(capped), clock),
    'Test not sent: The website’s daily test limit is reached. Tests work again after @86400.',
  );
});

test('times offline: the history and its lines', () => {
  const incident = {
    id: 'a1b2c3d4e5f60718',
    state: 'resolved',
    silentSince: 1,
    resolvedAt: 9,
    alertedAt: 4,
    note: null,
  };
  assert.equal(
    incidentLine(incident, clock),
    'Offline @1–@9; your phone was notified at @4.',
  );
  assert.equal(
    incidentLine({ ...incident, alertedAt: null }, clock),
    'Offline @1–@9.',
  );
  assert.equal(
    incidentLine({ ...incident, resolvedAt: null, alertedAt: null }, clock),
    'Offline since @1.',
  );
  assert.equal(
    incidentLine({ ...incident, silentSince: null }, clock),
    'Offline until @9; your phone was notified at @4.',
  );
  assert.equal(
    incidentLine(
      { ...incident, silentSince: null, resolvedAt: null, alertedAt: null },
      clock,
    ),
    'Offline.',
  );
  // The Mac's own note wins (it says why no notification was sent).
  const note = 'Offline 3:05 PM–3:40 PM; no notification (quiet hours).';
  assert.equal(incidentLine({ ...incident, note }, clock), note);
  assert.equal(
    historyTitle(read({ incidents: [incident, { ...incident, id: 'b2' }] })),
    'Times offline · 2',
  );
});

test('a development build says which test website it checks in with', () => {
  assert.equal(readAlarm(view())?.development, false);
  assert.equal(developmentLine(readAlarm(view())), null);
  const staging = 'bloomformac-alarm-staging.andrewsserrao.workers.dev';
  const dev = read({ development: true, host: staging });
  assert.equal(
    developmentLine(dev),
    `Development build: this Mac checks in with ${staging} (a test website), not bloomformac.com.`,
  );
  assert.equal(read({ development: 'yes' }), null);
});

test('website maintenance, test limits and the phone switch block the test button', () => {
  const problem = {
    code: 'paused',
    text: 'Offline notices are paused while bloomformac.com is under maintenance.',
    retryAt: 7200,
  };
  const paused = read({ problem });
  assert.equal(
    problemLine(paused, clock),
    'Offline notices are paused while bloomformac.com is under maintenance. Retrying at @7200.',
  );
  assert.equal(
    testBlocked(paused, 100),
    'Tests paused · website maintenance.',
  );
  const back = read({ resumeBy: 6000 });
  assert.equal(
    resumeLine(back, clock),
    'Maintenance over · notices may lag until ~@6000.',
  );
  assert.equal(resumeLine(read(), clock), null);
  assert.equal(testBlocked(back, 100), null);
  const limited = {
    ...baseTest,
    at: null,
    phones: 1,
    delivered: 0,
    retryAt: 86400,
    error: 'The website’s daily test limit is reached.',
  };
  const capped = read({ test: limited });
  assert.equal(testBlocked(capped, 100), 'Test limit reached · try later.');
  assert.equal(testBlocked(capped, 86401), null);
  assert.equal(
    testBlocked(read({ test: { ...limited, pending: true } }), 100),
    'Test on its way.',
  );
  // Phone off for Offline notices: the Mac refuses the test, so the button says why first.
  assert.equal(testBlocked(read({ phoneSwitch: false }), 100), TEXT.phoneOff);
  // An older Mac's test result (no refused, reason or retryAt) still reads.
  const { refused, reason, retryAt, ...older } = limited;
  assert.equal(read({ test: older })?.test?.refused, 0);
  assert.equal(read({ resumeBy: 'soon' }), null);
});

test('turning on: from the Mac, with a phone, Phone on for Offline notices, and the box ticked', () => {
  const offView = read(off);
  assert.equal(enableBlocker(offView, true), null);
  assert.equal(
    enableBlocker(offView, false),
    'Tick the box to agree to the check-ins.',
  );
  assert.equal(
    enableBlocker({ ...offView, phoneSwitch: false }, false),
    'Turn on Phone for Offline notices above.',
  );
  assert.equal(
    enableBlocker({ ...offView, phoneReady: false, phoneSwitch: false }, false),
    'Turn on phone notifications first (above).',
  );
  assert.equal(
    enableBlocker(
      { ...offView, remote: true, phoneReady: false, phoneSwitch: false },
      false,
    ),
    'Turn on from BloomGauge on the Mac.',
  );
  // The card's own "viewed from the phone" flag counts too.
  assert.equal(enableBlocker(offView, true, true), TEXT.macOnly);
});

test('replies: a view, a build without offline notices, or a line to show', () => {
  assert.deepEqual(readReply(200, view()), { view: readAlarm(view()) });
  assert.deepEqual(readReply(404, null), { missing: true });
  assert.deepEqual(readReply(503, { error: 'x' }), {
    error: 'Not connected yet.',
  });
  assert.deepEqual(readReply(200, { ...view(), phoneSwitch: undefined }), {
    error: 'Offline notices couldn’t be read. Update BloomGauge.',
  });
  // A write's refusal carries the Mac's words; without them, a plain fallback.
  assert.deepEqual(
    readReply(400, { error: 'Offline notices are off.' }, true),
    { error: 'Offline notices are off.' },
  );
  assert.deepEqual(readReply(404, null, true), {
    error: 'Could not save this. Try again.',
  });
  assert.deepEqual(readReply(400, { error: '' }, true), {
    error: 'Could not save this. Try again.',
  });
  assert.deepEqual(readReply(400, { error: 'x'.repeat(301) }, true), {
    error: 'Could not save this. Try again.',
  });
  assert.deepEqual(readReply(200, view(), true), { view: readAlarm(view()) });
});

test('the card hides only after two reads without offline notices', () => {
  const missing = { missing: true };
  const good = { view: readAlarm(view()) };
  const failed = { error: 'Not connected yet.' };
  const run = (replies) => {
    let misses = 0;
    let hide = false;
    for (const reply of replies) ({ misses, hide } = nextMisses(misses, reply));
    return hide;
  };
  assert.equal(run([missing]), false); // one can be a restart during an update
  assert.equal(run([missing, missing]), true);
  assert.equal(run([missing, good, missing]), false);
  assert.equal(run([missing, failed, missing]), true); // a failed read isn't a good one
  assert.equal(run([good, failed, good]), false);
});

test('reads come every 3 s while something is on its way, else every 30 s', () => {
  assert.equal(pollMs(null), 30000);
  assert.equal(pollMs(read()), 30000);
  assert.equal(pollMs(read({ phase: 'starting' })), 3000);
  assert.equal(
    pollMs(
      read({
        ...off,
        phase: 'turning-off',
        deletion: {
          pending: true,
          nextAttemptAt: 60,
          paused: false,
          deletedAt: null,
        },
      }),
    ),
    3000,
  );
  assert.equal(
    pollMs(read({ test: { ...baseTest, pending: true, at: null } })),
    3000,
  );
});

test('the ID, not-live and unreadable lines', () => {
  assert.equal(
    idLine(read()),
    'Check-in ID 3f9c0d6e (give it to support to have the website’s copy deleted).',
  );
  assert.equal(idLine(read(off)), null);
  assert.equal(
    notLiveLine('Not connected yet.'),
    'Not live right now. Not connected yet.',
  );
  assert.equal(notLiveLine(''), 'Not live right now.');
  assert.equal(
    TEXT.unreadable,
    'Offline notices couldn’t be read. Update BloomGauge.',
  );
});

test('the explanation says what happens and follows the chosen wait; never earnings', () => {
  assert.equal(
    explainText(),
    'A Mac that’s asleep, crashed, unplugged or offline can’t send a notification itself. With offline notices on, BloomGauge checks in with bloomformac.com every 5 minutes. If the check-ins stop for 15 minutes while this Mac should be running, you get a notification on your phone. Shut Down, Log Out, quitting BloomGauge and a pause or stop you made don’t count. When the Mac is back, BloomGauge tells you what happened (after your quiet hours, if you turned them on).',
  );
  assert.match(explainText(1800), /stop for 30 minutes while/);
  assert.equal(graceLabel(600), '10 minutes');
  assert.equal(TEXT.title, 'Tell me if this Mac goes offline');
  assert.match(TEXT.sent, /random ID made just for these notices/);
  assert.match(TEXT.sent, /“earning”/);
  assert.match(TEXT.sent, /BloomGauge version/);
  // Review A N10: the extra check-ins and the push key are said.
  assert.match(TEXT.sent, /sleeps, wakes, restarts or quits\.$/);
  assert.match(TEXT.sealed, /public push key with a signed pass/);
  assert.match(TEXT.never, /earnings/);
  assert.match(TEXT.never, /battery level/);
  assert.doesNotMatch(TEXT.lidDetail, /Apple menu/); // until the iPhone test confirms it
  assert.doesNotMatch(Object.values(TEXT).join(' ') + explainText(), /\$/);
});

// Andrew, Sep 29: notifications, never alarms. Every string this lib can put on the card.
test('no text the card shows says "alarm" or "alert"', () => {
  const lines = [
    ...Object.values(TEXT),
    ...SNOOZE_CHOICES.map(([, label]) => label),
    ...Object.values(STATE_WORDS),
    ...[600, 900, 1800, 3600].flatMap((g) => [explainText(g), graceLabel(g)]),
  ];
  const deletions = [
    { pending: true, nextAttemptAt: 60, paused: false, deletedAt: null },
    { pending: true, nextAttemptAt: null, paused: false, deletedAt: null },
    { pending: true, nextAttemptAt: null, paused: true, deletedAt: null },
  ];
  const quiets = [
    { enabled: true, start: '22:00', end: '07:00', usable: true },
    { enabled: false, start: '22:00', end: '07:00', usable: false },
    { enabled: true, start: '20:00', end: '09:00', usable: false },
  ];
  const views = [
    read(),
    read({
      ...off,
      deletion: { ...deletions[0], pending: false, deletedAt: 5 },
    }),
    read(off),
    read({ phase: 'starting', lastCheckInAt: null }),
    ...deletions.map((deletion) =>
      read({ ...off, phase: 'turning-off', deletion }),
    ),
    ...[...Object.keys(STATE_WORDS), 'unknown'].map((state) =>
      read({ armed: false, alertAt: null, state }),
    ),
    read({ alertAt: at(23, 20) }),
    read({ phoneSwitch: false, sealed: { phones: 0, expiresAt: null } }),
    read({ ...off, phoneReady: false, phoneSwitch: false }),
    read({ remote: true }),
    read({ development: true }),
    read({ resumeBy: 99 }),
    read({ settings: settings({ snoozeUntil: 5000 }) }),
    ...quiets.map((quietHours) => read({ quietHours })),
    read({
      test: { ...baseTest, pending: true, at: null },
      incidents: [
        {
          id: 'a1',
          state: 'resolved',
          silentSince: 1,
          resolvedAt: 9,
          alertedAt: 4,
          note: null,
        },
        {
          id: 'a2',
          state: null,
          silentSince: 1,
          resolvedAt: null,
          alertedAt: null,
          note: null,
        },
        {
          id: 'a3',
          state: null,
          silentSince: null,
          resolvedAt: 9,
          alertedAt: null,
          note: null,
        },
      ],
    }),
    read({ test: baseTest }),
    read({ test: { ...baseTest, delivered: 1, refused: 1, reason: 'Gone' } }),
    read({ test: { ...baseTest, delivered: 0, refused: 2 } }),
    read({ test: { ...baseTest, at: null, error: 'Wait.', retryAt: 9 } }),
    // The problem codes, with the Mac's final texts (OFFLINE-NOTICE-SPEC): the lib adds only
    // "Retrying at".
    ...[
      [
        'unreachable',
        'BloomGauge can’t reach bloomformac.com to check in, so offline notices may not reach you.',
      ],
      ['server', 'BloomGauge’s website couldn’t record the last check-ins.'],
      [
        'paused',
        'Offline notices are paused while bloomformac.com is under maintenance.',
      ],
      ['update', 'Offline notices need a newer BloomGauge. Update BloomGauge.'],
      [
        'credentials',
        'The website no longer accepts this Mac’s check-ins. Turn offline notices off and on again.',
      ],
      ['full', 'The website can’t take more Macs right now. Try again later.'],
      [
        'phones',
        'Can’t notify your phone: no phone gets BloomGauge notifications now. Turn them on again on your phone.',
      ],
      [
        'gone',
        'Can’t notify one of your phones: its notifications expired. Turn them on again on that phone.',
      ],
      [
        'rejected',
        'The website couldn’t use the notifications this Mac prepared. If this keeps happening, send a problem report.',
      ],
      [
        'clock',
        'Your Mac’s clock is off by more than an hour, so notifications can’t be prepared.',
      ],
      [
        'storage',
        'BloomGauge couldn’t save the offline notice settings on this Mac.',
      ],
      [
        'switch',
        'Phone is off for Offline notices in Notifications, so no notice can reach your phone.',
      ],
      [
        'unavailable',
        'bloomformac.com doesn’t offer offline notices yet. BloomGauge tries again later.',
      ],
    ].map(([code, text]) => read({ problem: { code, text, retryAt: 60 } })),
  ];
  assert.ok(views.every(Boolean), 'every fixture reads');
  for (const v of views) {
    lines.push(
      statusLine(v, clock),
      statusLine(v, clock, day),
      quietText(v, day),
      quietRange(v, day),
      phoneOffLine(v),
      problemLine(v, clock),
      pauseLine(v, 4000, clock),
      pauseMenu(v, 4000).text,
      ...pauseMenu(v, 4000).choices.map(([, label]) => label),
      testLine(v, clock),
      resumeLine(v, clock),
      testBlocked(v, 100),
      historyTitle(v),
      idLine(v),
      developmentLine(v),
      enableBlocker(v, false),
      enableBlocker(v, true),
      enableBlocker(v, true, true),
      ...v.incidents.map((i) => incidentLine(i, clock)),
    );
  }
  lines.push(
    notLiveLine('Not connected yet.'),
    ...[
      readReply(503, null),
      readReply(200, {}),
      readReply(400, null, true),
    ].map((r) => r.error),
  );
  const shown = lines.filter((line) => typeof line === 'string' && line);
  assert.ok(shown.length > 150, `${shown.length} strings checked`);
  for (const line of shown) assert.doesNotMatch(line, /alarm|alert/i);
});
