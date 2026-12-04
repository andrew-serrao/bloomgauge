import assert from 'node:assert/strict';
import test from 'node:test';
import { registerHooks } from 'node:module';
import fs from 'node:fs';
import { fileURLToPath, pathToFileURL } from 'node:url';

// lib/pulse-ruler.ts imports its neighbours without an extension, as the app does.
const root = new URL('../', import.meta.url);
registerHooks({
  resolve(specifier, context, next) {
    const parent = context.parentURL ?? '';
    if (
      (specifier.startsWith('./') || specifier.startsWith('../')) &&
      parent.startsWith(root.href) &&
      !parent.includes('/node_modules/')
    ) {
      const base = fileURLToPath(new URL(specifier, parent));
      for (const file of [base, base + '.ts'])
        if (fs.existsSync(file) && fs.statSync(file).isFile())
          return { url: pathToFileURL(file).href, shortCircuit: true };
    }
    return next(specifier, context);
  },
});
const {
  STEADY_PULSE_WINDOW,
  pulseSettled,
  pulseWindowOptions,
  pulseWindowText,
  readPulseWindow,
} = await import('./earnings-pulse.ts');
const { pulseRuler, rulerDial } = await import('./pulse-ruler.ts');

// JMe's M5 Ultra, Oct 3: four models (Gemma beside three Qwens), hour-end estimate ≈$0.30,
// hourly bars $0.25–0.35. Five minutes read 107.81¢/hour, 3.21× the set's 33.6¢ history,
// after a few long requests finished together. The same moment on the windows the collector
// now sends (native/test_live_earnings.py has the credits behind numbers like these). Since
// beta 57 the meter reads a money ruler for the whole Mac (lib/pulse-ruler.ts); here one with
// its usual hour at the set's 33.6¢ (an illustration: Fair 33.6¢, Good 45¢, Great 60¢, On fire
// from 80¢).
const ruler = pulseRuler({
  hours: 168,
  models: 4,
  p50: 0.336,
  p75: 0.45,
  p90: 0.6,
  p99Hour: 0.8,
  avg: 0.34,
  p99Minute: 2.2,
  normal: null,
  gemma: null,
  cell: null,
});
const windows = {
  60: { ratePerHour: 2.4, microUsd: 40000, seconds: 60, end: 1 },
  300: { ratePerHour: 1.0781, microUsd: 89842, seconds: 300, end: 1 },
  1800: { ratePerHour: 0.36, microUsd: 180000, seconds: 1800, end: 1 },
  3600: { ratePerHour: 0.29, microUsd: 290000, seconds: 3600, end: 1 },
};
const rating = (window) => {
  const reading = windows[window];
  return rulerDial(
    reading.ratePerHour,
    ruler,
    pulseSettled(window, reading.seconds),
  ).label;
};

test('the meter reads the steady 30 minutes by default, so a burst is not "On fire"', () => {
  assert.equal(readPulseWindow(null), STEADY_PULSE_WINDOW);
  assert.equal(STEADY_PULSE_WINDOW, '1800');
  // 36¢ on the steady window: a typical hour on this Mac.
  assert.equal(rating(readPulseWindow(null)), 'Fair');
  // The old default: three long requests' pay read as an hour's.
  assert.equal(rating('300'), 'On fire');
  // The hour reads like the hourly bars and the hour-end estimate: under a typical hour.
  assert.equal(rating('3600'), 'Quiet');
});

test('the averaging window is a per-device choice; unknown values fall back to steady', () => {
  assert.deepEqual(
    pulseWindowOptions.map((o) => o.value),
    ['1800', '3600', '300', '60'],
  );
  for (const value of ['60', '300', '1800', '3600'])
    assert.equal(readPulseWindow(value), value);
  for (const junk of [undefined, '', '900', 300, '5m', {}])
    assert.equal(readPulseWindow(junk), '1800');
});

test('a long window early in a session settles before it rates', () => {
  assert.equal(pulseSettled('1800', 300), false);
  assert.equal(pulseSettled('1800', null), false);
  assert.equal(pulseSettled('3600', 599), false);
  assert.equal(pulseSettled('1800', 600), true);
  // The quick views keep rating as before.
  assert.equal(pulseSettled('300', 20), true);
  assert.equal(pulseSettled('60', 20), true);
});

test('the window line says how much warm time it holds, in plain words', () => {
  assert.deepEqual(pulseWindowText('1800', { seconds: 1800 }), {
    desktop: '30-minute confirmed window',
    mobile: '30m window',
  });
  assert.deepEqual(pulseWindowText('1800', { seconds: 725 }), {
    desktop: '30-minute confirmed window · 12 warm minutes so far',
    mobile: '30m window · 12m warm',
  });
  assert.equal(
    pulseWindowText('3600', { seconds: 61 }).desktop,
    '1-hour confirmed window · 1 warm minute so far',
  );
  assert.deepEqual(pulseWindowText('300', { seconds: 40 }), {
    desktop: '5-minute confirmed window · 40 warm seconds so far',
    mobile: '5m window · 40s warm',
  });
  assert.equal(
    pulseWindowText('60', null).desktop,
    '60-second confirmed window',
  );
});

// Beta 57: the "× this model’s historical average" line left the meter (pulseComparisonLabel is
// gone); the line under it is time of day on this Mac (lib/pulse-ruler.test.mjs normalLine) or
// a typed reference's "1.3× your reference".
