import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import {
  TEMPERATURE_LABELS,
  TEMPERATURE_PREFERENCES,
  TEMPERATURE_STORAGE_KEY,
  formatTemperature,
  localeTemperatureUnit,
  parseTemperaturePreference,
  readTemperaturePreference,
  resolveTemperatureUnit,
  temperatureChartLabels,
  temperatureIn,
  temperatureSamples,
  temperatureChoiceLabel,
  macTemperatureUnit,
  autoTemperatureUnit,
  temperatureSymbol,
  thermalBandLegend,
  thermalBandOf,
  writeTemperaturePreference,
} from './temperature.ts';

const read = (relative) =>
  fs.readFileSync(new URL(`../${relative}`, import.meta.url), 'utf8');
const memoryStorage = (initial = {}) => {
  const values = { ...initial };
  return {
    values,
    getItem: (key) => (key in values ? values[key] : null),
    setItem: (key, value) => {
      values[key] = String(value);
    },
  };
};
const throwing = {
  getItem() {
    throw new Error('SecurityError');
  },
  setItem() {
    throw new Error('QuotaExceededError');
  },
};
const close = (actual, expected) =>
  assert.ok(Math.abs(actual - expected) < 1e-9, `${actual} ≉ ${expected}`);

test('converts between °C and °F both ways', () => {
  assert.equal(temperatureIn(0, 'C', 'F'), 32);
  assert.equal(temperatureIn(100, 'C', 'F'), 212);
  assert.equal(temperatureIn(-40, 'C', 'F'), -40);
  close(temperatureIn(37, 'C', 'F'), 98.6);
  assert.equal(temperatureIn(212, 'F', 'C'), 100);
  assert.equal(temperatureIn(32, 'F', 'C'), 0);
  close(temperatureIn(temperatureIn(61.7, 'C', 'F'), 'F', 'C'), 61.7);
  // Same unit passes through untouched.
  assert.equal(temperatureIn(55.25, 'C', 'C'), 55.25);
  assert.equal(temperatureIn(131.45, 'F', 'F'), 131.45);
});

test('a missing or broken reading stays missing', () => {
  for (const value of [null, undefined, NaN, Infinity])
    for (const [from, to] of [
      ['C', 'F'],
      ['F', 'C'],
      ['C', 'C'],
    ])
      assert.equal(temperatureIn(value, from, to), null);
});

test('Auto picks °F only where the region uses it', () => {
  for (const tag of ['en-US', 'es-US', 'en', 'en-PR', 'en-BS', 'en-LR', 'my'])
    assert.equal(localeTemperatureUnit(tag), 'F', tag);
  for (const tag of ['en-GB', 'en-CA', 'en-AU', 'de-DE', 'fr', 'ja', 'pt-BR'])
    assert.equal(localeTemperatureUnit(tag), 'C', tag);
  // The first usable tag decides; junk tags are skipped.
  assert.equal(localeTemperatureUnit(['en-GB', 'en-US']), 'C');
  assert.equal(localeTemperatureUnit(['en-US', 'en-GB']), 'F');
  assert.equal(localeTemperatureUnit(['not a tag!', 'en-US']), 'F');
  // Nothing to go on: °C, the world default.
  for (const locales of [[], null, undefined, ['not a tag!']])
    assert.equal(localeTemperatureUnit(locales), 'C');
});

test('a saved °C or °F wins over the region', () => {
  assert.equal(resolveTemperatureUnit('auto', 'en-US'), 'F');
  assert.equal(resolveTemperatureUnit('auto', 'en-GB'), 'C');
  for (const locales of ['en-US', 'en-GB', [], null]) {
    assert.equal(resolveTemperatureUnit('C', locales), 'C');
    assert.equal(resolveTemperatureUnit('F', locales), 'F');
  }
});

test('unknown or missing saved values mean Auto', () => {
  for (const value of [null, undefined, '', 'c', 'f', 'celsius', 'Auto', 1, {}])
    assert.equal(parseTemperaturePreference(value), 'auto');
  for (const value of TEMPERATURE_PREFERENCES)
    assert.equal(parseTemperaturePreference(value), value);
});

test('the choice round-trips through storage', () => {
  const storage = memoryStorage();
  assert.equal(readTemperaturePreference(storage), 'auto');
  assert.equal(writeTemperaturePreference(storage, 'C'), true);
  assert.equal(storage.values[TEMPERATURE_STORAGE_KEY], 'C');
  assert.equal(readTemperaturePreference(storage), 'C');
  assert.equal(writeTemperaturePreference(storage, 'auto'), true);
  assert.equal(readTemperaturePreference(storage), 'auto');
  assert.equal(
    readTemperaturePreference(
      memoryStorage({ [TEMPERATURE_STORAGE_KEY]: 'kelvin' }),
    ),
    'auto',
  );
});

test('blocked or missing storage falls back without throwing', () => {
  assert.equal(readTemperaturePreference(throwing), 'auto');
  assert.equal(readTemperaturePreference(null), 'auto');
  assert.equal(readTemperaturePreference(undefined), 'auto');
  assert.equal(writeTemperaturePreference(throwing, 'F'), false);
  assert.equal(writeTemperaturePreference(null, 'F'), false);
});

test('the override persists across a reload and syncs other windows', async (t) => {
  const storage = memoryStorage();
  const handlers = {};
  const realNavigator = Object.getOwnPropertyDescriptor(
    globalThis,
    'navigator',
  );
  globalThis.window = {
    localStorage: storage,
    addEventListener: (type, fn) => {
      (handlers[type] ??= []).push(fn);
    },
  };
  Object.defineProperty(globalThis, 'navigator', {
    value: { languages: ['en-GB'], language: 'en-GB' },
    configurable: true,
  });
  t.after(() => {
    delete globalThis.window;
    if (realNavigator)
      Object.defineProperty(globalThis, 'navigator', realNavigator);
    else delete globalThis.navigator;
  });

  const first = await import('./temperature.ts?page=1');
  let calls = 0;
  const stop = first.subscribeTemperaturePreference(() => calls++);
  assert.equal(first.getTemperaturePreference(), 'auto');
  assert.equal(first.getTemperatureUnit(), 'C'); // UK browser: Auto is °C
  first.setTemperaturePreference('F');
  assert.equal(calls, 1);
  assert.equal(first.getTemperatureUnit(), 'F');
  assert.equal(storage.values[TEMPERATURE_STORAGE_KEY], 'F');

  // A fresh page load reads the saved choice back.
  const second = await import('./temperature.ts?page=2');
  assert.equal(second.getTemperaturePreference(), 'F');
  assert.equal(second.getTemperatureUnit(), 'F');

  // Another window saving °C updates this one.
  for (const fn of handlers.storage)
    fn({ key: TEMPERATURE_STORAGE_KEY, newValue: 'C' });
  assert.equal(first.getTemperatureUnit(), 'C');
  assert.equal(calls, 2);
  for (const fn of handlers.storage) fn({ key: 'bloom-theme', newValue: 'F' });
  assert.equal(calls, 2);

  // Back to Auto: follows the browser's region again.
  first.setTemperaturePreference('auto');
  assert.equal(first.getTemperatureUnit(), 'C');
  Object.defineProperty(globalThis, 'navigator', {
    value: { languages: ['en-US'], language: 'en-US' },
    configurable: true,
  });
  for (const fn of handlers.languagechange) fn();
  assert.equal(first.getTemperatureUnit(), 'F');
  stop();
});

test('labels name the unit in use', () => {
  assert.deepEqual(TEMPERATURE_LABELS, { auto: 'Auto', C: '°C', F: '°F' });
  assert.equal(temperatureSymbol('C'), '°C');
  assert.equal(temperatureSymbol('F'), '°F');
  assert.deepEqual(temperatureChartLabels('F'), {
    option: 'Temperature °F',
    cpu: 'CPU °F',
    gpu: 'GPU °F',
    suffix: ' °F',
  });
  assert.deepEqual(temperatureChartLabels('C'), {
    option: 'Temperature °C',
    cpu: 'CPU °C',
    gpu: 'GPU °C',
    suffix: ' °C',
  });
  assert.equal(temperatureChoiceLabel('auto', 'F'), 'Auto (°F)');
  assert.equal(temperatureChoiceLabel('auto', 'C'), 'Auto (°C)');
  assert.equal(temperatureChoiceLabel('C', 'F'), '°C');
  assert.equal(temperatureChoiceLabel('F', 'C'), '°F');
  // Pass 3: the buttons say Auto / °C / °F; Auto's unit is in its name and on hover.
  const setting = read('components/dashboard/temperature-setting.tsx');
  assert.match(
    setting,
    /aria-label=\{temperatureChoiceLabel\(choice, auto\)\}/,
  );
  assert.match(setting, />\s*\{TEMPERATURE_LABELS\[choice\]\}\s*<\/button>/);
});

test('Auto follows the unit the Mac app passes in, not the page language', () => {
  const g = globalThis;
  try {
    delete g.__bloomMacTemperatureUnit;
    assert.equal(macTemperatureUnit(), null);
    g.__bloomMacTemperatureUnit = 'C';
    assert.equal(macTemperatureUnit(), 'C');
    assert.equal(autoTemperatureUnit(), 'C');
    g.__bloomMacTemperatureUnit = 'F';
    assert.equal(autoTemperatureUnit(), 'F');
    g.__bloomMacTemperatureUnit = 'kelvin';
    assert.equal(macTemperatureUnit(), null);
  } finally {
    delete g.__bloomMacTemperatureUnit;
  }
});

test('whole-degree readings round as before', () => {
  assert.equal(formatTemperature(157.6, 'F'), '158°F');
  assert.equal(formatTemperature(69.5, 'C'), '70°C');
  assert.equal(formatTemperature(temperatureIn(158, 'F', 'C'), 'C'), '70°C');
  assert.equal(formatTemperature(null, 'F'), '—');
  assert.equal(formatTemperature(undefined, 'C'), '—');
  assert.equal(formatTemperature(NaN, 'C'), '—');
});

test('display bands are the same in either unit', () => {
  assert.deepEqual(
    thermalBandLegend('F').map((b) => b.text),
    ['Cool <104°', 'Normal 104–175°', 'Warm 176–193°', 'Hot ≥194°'],
  );
  assert.deepEqual(
    thermalBandLegend('C').map((b) => b.text),
    ['Cool <40°', 'Normal 40–79°', 'Warm 80–89°', 'Hot ≥90°'],
  );
  for (const unit of ['C', 'F'])
    assert.deepEqual(
      thermalBandLegend(unit).map((b) => b.band),
      ['cool', 'normal', 'warm', 'hot'],
    );
  const cases = [
    [null, 'unavailable'],
    [undefined, 'unavailable'],
    [NaN, 'unavailable'],
    [39.9, 'cool'],
    [40, 'normal'],
    [79.9, 'normal'],
    [80, 'warm'],
    [89.9, 'warm'],
    [90, 'hot'],
    [105, 'hot'],
  ];
  for (const [celsius, band] of cases)
    assert.equal(thermalBandOf(celsius), band, String(celsius));
  // Today's °F edges (104 / 176 / 194) land in the same bands.
  for (const [f, band] of [
    [103.9, 'cool'],
    [104, 'normal'],
    [175.9, 'normal'],
    [176, 'warm'],
    [194, 'hot'],
  ])
    assert.equal(thermalBandOf(temperatureIn(f, 'F', 'C')), band, String(f));
});

test('chart samples carry temperatures in the chosen unit', () => {
  const samples = [
    { at: 1, cpuTempF: 122, gpuTempF: 140, cpuPercent: 30 },
    { at: 2, cpuTempF: null, gpuTempF: undefined },
  ];
  const f = temperatureSamples(samples, 'F');
  assert.deepEqual(f[0], { ...samples[0], cpuTemp: 122, gpuTemp: 140 });
  const c = temperatureSamples(samples, 'C');
  assert.equal(c[0].cpuTemp, 50);
  assert.equal(c[0].gpuTemp, 60);
  assert.equal(c[0].cpuPercent, 30);
  assert.equal(c[0].cpuTempF, 122);
  assert.equal(c[1].cpuTemp, null);
  assert.equal(c[1].gpuTemp, null);
  assert.equal(samples[0].cpuTemp, undefined); // input left alone
});

test('screens take the unit from the setting, never a fixed °F', () => {
  const sources = [
    'app/page.tsx',
    ...fs
      .readdirSync(new URL('../components/dashboard/', import.meta.url))
      .filter((name) => name.endsWith('.tsx'))
      .map((name) => `components/dashboard/${name}`),
  ];
  for (const file of sources) {
    const code = read(file)
      .split('\n')
      .filter((line) => !/^\s*(\/\/|\/\*|\*)/.test(line))
      .join('\n');
    assert.doesNotMatch(code, /°[CF]/, file);
    assert.doesNotMatch(code, /\*\s*1\.8\s*\+\s*32/, file);
  }
  // Beta 56: both settings on More › Settings; redesign pass 2 puts Temperature last, after
  // Privacy (spec §4).
  const settings = read('components/dashboard/settings-screen.tsx');
  assert.match(settings, /<AppearanceSetting \/>/);
  assert.ok(
    settings.indexOf('<PrivacySettings />') <
      settings.indexOf('<TemperatureSetting />'),
  );
});
