// Temperature unit: Auto (follows the Mac's or phone's region), °C or °F.
// Saved per browser in localStorage, like the appearance (lib/theme.ts), so the
// phone keeps its own choice. The API sends °C in the live snapshot
// (hardware.cpuTemp / gpuTemp) and °F in hardware history and My Macs
// summaries (cpuTempF / gpuTempF); every reading on screen goes through
// temperatureIn, so the conversion lives here and nowhere else.

export type TemperatureUnit = 'C' | 'F';
export type TemperaturePreference = 'auto' | TemperatureUnit;

export const TEMPERATURE_STORAGE_KEY = 'bloom-temperature-unit';
export const TEMPERATURE_PREFERENCES: readonly TemperaturePreference[] = [
  'auto',
  'C',
  'F',
];
export const TEMPERATURE_LABELS: Record<TemperaturePreference, string> = {
  auto: 'Auto',
  C: '°C',
  F: '°F',
};

// Regions whose everyday temperatures are in °F: the US and its territories,
// and the few countries that still use it.
const FAHRENHEIT_REGIONS = new Set([
  'US',
  'PR',
  'GU',
  'VI',
  'AS',
  'MP',
  'UM',
  'LR',
  'MM',
  'BS',
  'BZ',
  'KY',
  'PW',
  'FM',
  'MH',
]);

type ReadableStorage = Pick<Storage, 'getItem'>;
type WritableStorage = Pick<Storage, 'setItem'>;

export function parseTemperaturePreference(
  value: unknown,
): TemperaturePreference {
  return value === 'C' || value === 'F' || value === 'auto' ? value : 'auto';
}

/** °F for a locale whose region uses it (a bare language takes its likely
 * region: 'en' is the US), else °C. The first tag with a region decides. */
export function localeTemperatureUnit(
  locales: readonly string[] | string | null | undefined,
): TemperatureUnit {
  const tags = typeof locales === 'string' ? [locales] : (locales ?? []);
  for (const tag of tags) {
    try {
      const region = new Intl.Locale(tag).maximize().region;
      if (region) return FAHRENHEIT_REGIONS.has(region) ? 'F' : 'C';
    } catch {
      // Not a language tag: try the next one.
    }
  }
  return 'C';
}

export function resolveTemperatureUnit(
  preference: TemperaturePreference,
  locales: readonly string[] | string | null | undefined,
): TemperatureUnit {
  return preference === 'auto' ? localeTemperatureUnit(locales) : preference;
}

/** Saved choice, or Auto when storage is missing, blocked or holds junk. */
export function readTemperaturePreference(
  storage: ReadableStorage | null | undefined,
): TemperaturePreference {
  try {
    return parseTemperaturePreference(
      storage?.getItem(TEMPERATURE_STORAGE_KEY),
    );
  } catch {
    return 'auto';
  }
}

/** Returns false when the choice could not be saved (it still applies now). */
export function writeTemperaturePreference(
  storage: WritableStorage | null | undefined,
  preference: TemperaturePreference,
): boolean {
  try {
    if (!storage) return false;
    storage.setItem(TEMPERATURE_STORAGE_KEY, preference);
    return true;
  } catch {
    return false;
  }
}

/** A reading in the unit to show. `from` is the unit the API sent it in. */
export function temperatureIn(
  value: number | null | undefined,
  from: TemperatureUnit,
  to: TemperatureUnit,
): number | null {
  if (value == null || !Number.isFinite(value)) return null;
  if (from === to) return value;
  return to === 'F' ? value * 1.8 + 32 : (value - 32) / 1.8;
}

export const temperatureSymbol = (unit: TemperatureUnit) =>
  unit === 'C' ? '°C' : '°F';

/** Whole degrees with the unit ('72°F'), or a dash when there is no reading. */
export function formatTemperature(
  value: number | null | undefined,
  unit: TemperatureUnit,
): string {
  return value == null || !Number.isFinite(value)
    ? '—'
    : `${Math.round(value)}${temperatureSymbol(unit)}`;
}

/** Hardware history with cpuTemp / gpuTemp added in the unit to show. */
export function temperatureSamples<
  T extends { cpuTempF?: number | null; gpuTempF?: number | null },
>(
  samples: readonly T[],
  unit: TemperatureUnit,
): (T & { cpuTemp: number | null; gpuTemp: number | null })[] {
  return samples.map((point) => ({
    ...point,
    cpuTemp: temperatureIn(point.cpuTempF, 'F', unit),
    gpuTemp: temperatureIn(point.gpuTempF, 'F', unit),
  }));
}

// Display bands for the Hardware tiles (not Apple safety limits), set in °C.
export type ThermalBand = 'unavailable' | 'cool' | 'normal' | 'warm' | 'hot';
const BAND_EDGES_C = { normal: 40, warm: 80, hot: 90 } as const;

export function thermalBandOf(celsius: number | null | undefined): ThermalBand {
  if (celsius == null || !Number.isFinite(celsius)) return 'unavailable';
  return celsius < BAND_EDGES_C.normal
    ? 'cool'
    : celsius < BAND_EDGES_C.warm
      ? 'normal'
      : celsius < BAND_EDGES_C.hot
        ? 'warm'
        : 'hot';
}

/** The band key under the tiles: 'Cool <104°' … 'Hot ≥194°' in °F. */
export function thermalBandLegend(unit: TemperatureUnit) {
  const edge = (c: number) => Math.round(temperatureIn(c, 'C', unit) ?? c);
  const normal = edge(BAND_EDGES_C.normal),
    warm = edge(BAND_EDGES_C.warm),
    hot = edge(BAND_EDGES_C.hot);
  return [
    { band: 'cool', text: `Cool <${normal}°` },
    { band: 'normal', text: `Normal ${normal}–${warm - 1}°` },
    { band: 'warm', text: `Warm ${warm}–${hot - 1}°` },
    { band: 'hot', text: `Hot ≥${hot}°` },
  ] as const satisfies readonly { band: ThermalBand; text: string }[];
}

/** Hardware chart labels for the unit. */
export function temperatureChartLabels(unit: TemperatureUnit) {
  const symbol = temperatureSymbol(unit);
  return {
    option: `Temperature ${symbol}`,
    cpu: `CPU ${symbol}`,
    gpu: `GPU ${symbol}`,
    suffix: ` ${symbol}`,
  };
}

/** A choice's button label; Auto names the unit it picks right now: "Auto (°C)". */
export function temperatureChoiceLabel(
  choice: TemperaturePreference,
  autoUnit: TemperatureUnit,
): string {
  return choice === 'auto'
    ? `${TEMPERATURE_LABELS.auto} (${temperatureSymbol(autoUnit)})`
    : TEMPERATURE_LABELS[choice];
}

// -- browser side --
const listeners = new Set<() => void>();
let current: TemperaturePreference | null = null;

function safeStorage(): Storage | null {
  try {
    return window.localStorage;
  } catch {
    return null;
  }
}

/** The browser's languages, most preferred first (empty outside a browser). */
export function browserLocales(): readonly string[] {
  try {
    const nav = globalThis.navigator;
    if (nav?.languages?.length) return nav.languages;
    if (nav?.language) return [nav.language];
  } catch {
    // No navigator.
  }
  try {
    return [Intl.DateTimeFormat().resolvedOptions().locale];
  } catch {
    return [];
  }
}

export function getTemperaturePreference(): TemperaturePreference {
  if (current === null) current = readTemperaturePreference(safeStorage());
  return current;
}

/** The Mac's own unit, which the app passes in (System Settings › Language & Region ›
 * Temperature): the page's language is the app's, not the Mac's region. Null in a browser. */
export function macTemperatureUnit(): TemperatureUnit | null {
  try {
    const unit = (globalThis as { __bloomMacTemperatureUnit?: unknown })
      .__bloomMacTemperatureUnit;
    return unit === 'C' || unit === 'F' ? unit : null;
  } catch {
    return null;
  }
}

/** What Auto picks here: the Mac's setting in the app, else the browser's region. */
export function autoTemperatureUnit(): TemperatureUnit {
  return macTemperatureUnit() ?? localeTemperatureUnit(browserLocales());
}

export function getTemperatureUnit(): TemperatureUnit {
  const preference = getTemperaturePreference();
  return preference === 'auto' ? autoTemperatureUnit() : preference;
}

export function setTemperaturePreference(preference: TemperaturePreference) {
  current = parseTemperaturePreference(preference);
  writeTemperaturePreference(safeStorage(), current);
  listeners.forEach((listener) => listener());
}

let watching = false;
function watch() {
  if (watching || typeof window === 'undefined') return;
  watching = true;
  const changed = () => listeners.forEach((listener) => listener());
  try {
    window.addEventListener('storage', (event) => {
      if (event.key !== TEMPERATURE_STORAGE_KEY) return;
      current = parseTemperaturePreference(event.newValue);
      changed();
    });
    // Auto follows a language or region change without a reload.
    window.addEventListener('languagechange', changed);
  } catch {
    // No events: the choice still applies on the next load.
  }
}

export function subscribeTemperaturePreference(listener: () => void) {
  watch();
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}
