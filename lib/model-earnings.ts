import {
  cumulativeEarnings,
  projectedCumulative,
  type CumulativePoint,
  type ModelProjection,
} from './cumulative-earnings';

export const UNATTRIBUTED = '__unattributed_earnings__';
export const ALL_EARNINGS = '__all_earnings__';
// Model identity colours: the dataviz skill's validated categorical palette (OKLCH band, chroma
// floor, colour-blind separation checked against this app's card surfaces), dark steps here and
// light steps in tools/theme-palette.mjs lightOverrides. The previous pastels sat too close
// together (gemma's mint vs teal, amber vs yellow; deutan dE 5). Slots 1-3 (aqua, orange, blue)
// stay distinct from each other for every reader and go to the busiest models; slots 4-8 also
// get a dashed line where lines are drawn (modelDash), so a colour-blind reader can still tell
// them from slots 1-3 (e.g. yellow vs orange, violet vs blue).
const colors = [
  'var(--c-199e70)', // aqua
  'var(--c-d95926)', // orange
  'var(--c-3987e5)', // blue
  'var(--c-c98500)', // yellow
  'var(--c-9085e9)', // violet
  'var(--c-e66767)', // red
  'var(--c-008300)', // green
  'var(--c-d55181)', // magenta
];
const known: Record<string, string> = {
  'gemma-4-26b-qat-4bit': colors[0],
  'gpt-oss-20b': colors[1],
  'qwen3.6-35b-a3b-vl-mtp-mxfp8': colors[2],
  'EigenLabs/Qwen3.8-27B-4bit-mtp': colors[3],
  'qwen3.5-35b-a3b': colors[4],
  'nvidia-nemotron-3.5-lightning': colors[5],
  'Qwen3.5-9B': colors[6],
  'ternary-bonsai-2-27b': colors[7],
  // MiMo V2.6 Flash (Oct 20): unpinned it hashed to Nemotron's red, and both sit in the network
  // demand card's top six. Magenta is Bonsai 27B's, a 2% model there; dashed like every slot 4-8.
  'mimo-v2.6-flash-mopd': colors[7],
  // Ternary Bonsai 2 9B (Oct 15): 8 slots for 9 models, so it shares violet with Qwen 3.5 35B (its
  // exact id already hashed here; pinned so other spellings follow). They clash only on a Mac that
  // earned on both, and the 35B needs 48 GB and up (native/model_fit.py); the 9B loads from 24 GB.
  // Dashed like every slot 4-8. A 9th colour needs the dataviz check first.
  'EigenLabs/Ternary-Bonsai-2-9B-MLX-2bit': colors[4],
  // Nemotron 3.5 Super and GLM 5.3 Flash (Oct 22, provider 0.10.0): 128 GB and 256 GB Mac models,
  // so neither reaches the 48 GB Macs most of the 8 slots are used on. Super shares Lightning's red
  // (one family, 48 GB vs 128 GB); GLM shares green with Qwen 3.5 9B (a 24 GB model, rarely earned
  // on beside a 256 GB model). Dashed like every slot 4-8. A 9th colour needs the dataviz check.
  'nvidia-nemotron-3.5-super': colors[5],
  'glm-5.3-flash': colors[6],
  base_reward: 'var(--c-8493a8)',
  [UNATTRIBUTED]: 'var(--c-b5aa96)',
};

// The same model under another spelling (case, an org prefix like 'EigenLabs/') keeps its colour.
const knownLoose: Record<string, string> = Object.fromEntries(
  Object.entries(known).map(([id, c]) => [looseId(id), c]),
);
function looseId(model: string): string {
  return model.toLowerCase().replace(/^[^/]*\//, '');
}

export function modelColor(model: string): string {
  if (Object.hasOwn(known, model)) return known[model];
  const loose = looseId(model);
  if (Object.hasOwn(knownLoose, loose)) return knownLoose[loose];
  let hash = 0;
  for (const character of model)
    hash = (hash * 31 + character.charCodeAt(0)) >>> 0;
  return colors[hash % colors.length];
}

/** A line's dash for slots 4-8 (secondary encoding next to colour); undefined: solid. */
export function modelDash(model: string): string | undefined {
  const slot = colors.indexOf(modelColor(model));
  return slot >= 3 ? '6 3' : undefined;
}

// Signed adjustments and zero totals do not have a meaningful positive share.
// Keep microdollar precision; never clamp a negative amount into a proportion.
export function earningsShares(amounts: number[]): number[] | null {
  if (!amounts.length || amounts.some((value) => !Number.isFinite(value)))
    return null;
  const micro = amounts.map((value) => Math.round(value * 1e6));
  const total = micro.reduce((sum, value) => sum + value, 0);
  return total > 0 && micro.every((value) => value >= 0)
    ? micro.map((value) => (value / total) * 100)
    : null;
}

export type EarningsHour = {
  at: number;
  usd: number;
  categories: Record<string, number>;
};
export type TrackedEarningsHour = EarningsHour & {
  jobs: number | null;
  categoryJobs?: Record<string, number>;
};

// Filter the ledger before calculating any chart, summary, or job average.
// Category counts come from Monitor; older records may not include them.
export function filterEarningsHours(
  hours: TrackedEarningsHour[],
  model: string,
): TrackedEarningsHour[] {
  if (model === ALL_EARNINGS) return hours;
  return hours.map((h) => {
    const amounts = Object.fromEntries(
      Object.entries(h.categories).map(([key, value]) => [
        key,
        Math.round(value * 1e6),
      ]),
    );
    const remainder =
      Math.round(h.usd * 1e6) -
      Object.values(amounts).reduce((a, b) => a + b, 0);
    const usd =
      ((Object.hasOwn(amounts, model) ? amounts[model] : 0) +
        (model === UNATTRIBUTED ? remainder : 0)) /
      1e6;
    const recordedJobs =
      h.categoryJobs && Object.hasOwn(h.categoryJobs, model)
        ? h.categoryJobs[model]
        : undefined;
    const inferenceCategories = Object.keys(h.categories).filter(
      (key) => key !== 'base_reward',
    );
    const knownCount = Object.entries(h.categoryJobs ?? {})
      .filter(
        ([key, count]) =>
          key !== 'base_reward' && Number.isInteger(count) && count >= 0,
      )
      .reduce((sum, [, count]) => sum + count, 0);
    const countsContradict = h.jobs != null && knownCount > h.jobs;
    const countsComplete =
      !remainder &&
      h.categoryJobs &&
      inferenceCategories.every(
        (key) =>
          Object.hasOwn(h.categoryJobs!, key) &&
          Number.isInteger(h.categoryJobs![key]) &&
          h.categoryJobs![key] >= 0,
      ) &&
      inferenceCategories.reduce(
        (sum, key) => sum + h.categoryJobs![key],
        0,
      ) === h.jobs;
    const jobs =
      model === 'base_reward' || model === UNATTRIBUTED
        ? null
        : recordedJobs != null &&
            !countsContradict &&
            Number.isInteger(recordedJobs) &&
            recordedJobs >= 0
          ? recordedJobs
          : !Object.hasOwn(h.categories, model) && countsComplete
            ? 0
            : null;
    return { ...h, usd, jobs, categories: { [model]: usd } };
  });
}

export function earningsMetrics(
  hours: TrackedEarningsHour[],
  observedAt: number,
  coverageStartedAt?: number | null,
  coverageIntervals: { start: number; end: number }[] = [],
  unlocatedGaps = false,
) {
  return [...hours]
    .sort((a, b) => a.at - b.at)
    .map((h) => {
      const seconds = Math.max(
        0,
        Math.min(h.at + 3600, observedAt) -
          Math.max(h.at, coverageStartedAt ?? h.at),
      );
      const work = h.usd - (h.categories.base_reward ?? 0);
      // Hourly money cannot be split around unknown intervals. Preserve it,
      // but do not interpret missing time as observed zero-income runtime.
      const rateComplete =
        !unlocatedGaps &&
        !coverageIntervals.some(
          (gap) =>
            gap.start < Math.min(h.at + 3600, observedAt) &&
            gap.end > Math.max(h.at, coverageStartedAt ?? h.at),
        );
      return {
        ...h,
        seconds,
        rateComplete,
        perMinute: seconds && rateComplete ? h.usd / (seconds / 60) : null,
        perHour: seconds && rateComplete ? h.usd / (seconds / 3600) : null,
        perJob: h.jobs ? work / h.jobs : null,
      };
    });
}

/** The share of an hour bucket's earning time that lies inside [start, end], from 0 to 1. The
 * hour in progress only earned up to `observedAt`, so that is where its span ends. */
export function hourOverlap(
  at: number,
  start: number,
  end: number,
  observedAt = Infinity,
): number {
  const spanEnd = Math.min(at + 3600, observedAt);
  if (!(spanEnd > at)) return 1;
  return Math.max(
    0,
    Math.min(
      1,
      (Math.min(spanEnd, end) - Math.max(at, start)) / (spanEnd - at),
    ),
  );
}

/** Hour buckets cut to a window that starts or ends inside one. The ledger is hourly, so a
 * bucket that straddles an edge counts for the share of it inside, as if it earned evenly (a
 * "Last 1h" at :30 used to add two whole hours, "Last 5m" up to twelve times too much). The hour in
 * progress only earned until `observedAt`. A bucket wholly inside is returned as it is. Rates (per hour, per job) are a bucket's own and stay;
 * money, seconds and job counts shrink with the share. */
export function clipEarningsHours<
  T extends {
    at: number;
    usd: number;
    categories: Record<string, number>;
    jobs: number | null;
    seconds: number;
    categoryJobs?: Record<string, number>;
  },
>(hours: T[], start: number, end: number, observedAt = Infinity): T[] {
  return hours.map((h) => {
    const share = hourOverlap(h.at, start, end, observedAt);
    if (share >= 1) return h;
    const micro = Object.fromEntries(
      Object.entries(h.categories).map(([key, value]) => [
        key,
        Math.round(value * 1e6 * share),
      ]),
    );
    const remainder =
      Math.round(h.usd * 1e6) -
      Object.values(h.categories).reduce(
        (sum, value) => sum + Math.round(value * 1e6),
        0,
      );
    // The categories add up to the money in every bucket the ledger drew; keep it so.
    const usd =
      (Object.values(micro).reduce((a, b) => a + b, 0) +
        Math.round(remainder * share)) /
      1e6;
    return {
      ...h,
      usd,
      categories: Object.fromEntries(
        Object.entries(micro).map(([key, value]) => [key, value / 1e6]),
      ),
      jobs: h.jobs == null ? null : Math.round(h.jobs * share),
      seconds: h.seconds * share,
      ...(h.categoryJobs
        ? {
            categoryJobs: Object.fromEntries(
              Object.entries(h.categoryJobs).map(([key, value]) => [
                key,
                Math.round(value * share),
              ]),
            ),
          }
        : {}),
    };
  });
}

// Joint forecasts cannot be divided into guessed single-model rates.
export function filterModelProjection(
  projection: ModelProjection | undefined,
  model: string,
): ModelProjection | undefined {
  if (model === ALL_EARNINGS) return projection;
  return model !== 'base_reward' &&
    model !== UNATTRIBUTED &&
    projection?.models.length === 1 &&
    projection.models[0] === model
    ? projection
    : undefined;
}
/** The projection at the Manager's number (lib/expected-pay.ts, Andrew Oct 29: one pay figure a
 * model): a one-model projection's rate becomes the expected pay and its points scale with it
 * (the backend draws them at its own rate, straight in time). Unchanged without both figures. */
export function projectionOnExpected(
  projection: ModelProjection | undefined,
  usdPerHour: number | null | undefined,
): ModelProjection | undefined {
  const rate = projection?.ratePerHour;
  if (
    !projection ||
    projection.models.length !== 1 ||
    usdPerHour == null ||
    !Number.isFinite(usdPerHour) ||
    usdPerHour < 0 ||
    rate == null ||
    !(rate > 0)
  )
    return projection;
  const scale = usdPerHour / rate;
  return {
    ...projection,
    ratePerHour: usdPerHour,
    points: projection.points.map((p) => ({ ...p, additional: p.additional * scale })),
  };
}
export function projectedEarningsHour(
  hours: EarningsHour[],
  projection: ModelProjection | undefined,
  window: {
    start: number;
    end: number;
    at: number;
    observedAt: number;
    sourceReady: boolean;
  },
): number | null {
  const hour = hours.find((h) => h.at === window.start);
  if (
    !window.sourceReady ||
    !hour ||
    !projection ||
    projection.asOf < window.start ||
    window.observedAt < window.start ||
    projection.asOf >= window.end ||
    window.at - projection.asOf > 180
  )
    return null;
  return (
    projectedCumulative(
      [{ at: window.observedAt, cumulative: hour.usd }],
      projection,
      window.end,
    ).at(-1)?.predicted ?? null
  );
}

export type ModelEarningsRow = {
  at: number;
  byModel: Record<string, number | null>;
};

// Use integer microdollars, and retain any unlabelled remainder explicitly.
// Old hours can have a total without a complete model breakdown.
function microCategories(h: EarningsHour): Record<string, number> {
  const categories: Record<string, number> = Object.assign(
    Object.create(null),
    Object.fromEntries(
      Object.entries(h.categories).map(([model, usd]) => [
        model,
        Math.round(usd * 1e6),
      ]),
    ),
  );
  const remaining =
    Math.round(h.usd * 1e6) -
    Object.values(categories).reduce((a, b) => a + b, 0);
  if (remaining)
    categories[UNATTRIBUTED] = (categories[UNATTRIBUTED] ?? 0) + remaining;
  return categories;
}

export function modelEarnings(
  hours: EarningsHour[],
  observedAt: number,
  coverageStartedAt?: number | null,
) {
  const normalized = hours
    .map((h) => ({ ...h, categories: microCategories(h) }))
    .sort((a, b) => a.at - b.at);
  const names = [
    ...new Set(normalized.flatMap((h) => Object.keys(h.categories))),
  ].sort();
  const series = names.map((model, i) => ({
    model,
    key: `model_${i}`,
    color: modelColor(model),
    usd:
      normalized.reduce((total, h) => total + (h.categories[model] ?? 0), 0) /
      1e6,
  }));
  const hourly: ModelEarningsRow[] = normalized.map((h) => ({
    at: h.at,
    byModel: Object.fromEntries(
      series.map((s) => [s.key, (h.categories[s.model] ?? 0) / 1e6]),
    ),
  }));
  const cumulative: ModelEarningsRow[] = cumulativeEarnings(
    normalized,
    observedAt,
    coverageStartedAt,
  ).map((p) => ({ at: p.at, byModel: {} }));
  for (const s of series) {
    const running = cumulativeEarnings(
      normalized.map((h) => ({
        at: h.at,
        usd: (h.categories[s.model] ?? 0) / 1e6,
      })),
      observedAt,
      coverageStartedAt,
    );
    running.forEach((p, i) => {
      cumulative[i].byModel[s.key] = p.cumulative;
    });
  }
  return { series, hourly, cumulative };
}

/** The Earnings chart metrics whose "By model" parts add up to the combined
 * chart: hourly dollars, cumulative dollars and Earnings per hour (every model's
 * rate uses the same tracked time). USD / minute would only repeat the hourly
 * view, and USD / job leaves out base rewards, so its parts would not add up. */
export const BY_MODEL_METRICS: readonly string[] = [
  'usd',
  'cumulative',
  'perHour',
];

/** "By model" splits the combined total, so it needs all models selected. */
export function canBreakDownByModel(metric: string, model: string) {
  return model === ALL_EARNINGS && BY_MODEL_METRICS.includes(metric);
}

export type RateHour = EarningsHour & {
  /** Tracked (observed) seconds of the clock hour. */
  seconds: number;
  perHour: number | null;
};
export type HourlyRateRow = ModelEarningsRow & { perHour: number | null };

/**
 * The Earnings per hour chart rows, combined (`perHour`) and by model
 * (`byModel`, dollars per hour). "Per hour" means per tracked clock hour, as
 * the combined line and a single-model filter count it: a model's confirmed
 * dollars in the hour over the hour's tracked time, including time when other
 * models ran. So the models, base rewards and unattributed adjustments (each
 * its own series) add up to exactly the combined rate.
 *
 * Unknown stays blank (null), never $0: a model with nothing recorded in the
 * hour; every model in an hour whose rate is unknown (no tracked time, so no
 * division by zero, or a coverage gap); and a missing hourly record, which gets
 * a blank row so the line breaks instead of bridging it (bars leave it empty).
 */
export function hourlyRateRows(
  hours: RateHour[],
  series: { model: string; key: string }[],
): HourlyRateRow[] {
  const sorted = [...hours].sort((a, b) => a.at - b.at);
  const blank = () =>
    Object.fromEntries(series.map((s) => [s.key, null])) as Record<
      string,
      number | null
    >;
  return sorted.flatMap((h, i) => {
    const known = h.perHour != null && h.seconds > 0;
    const amounts = microCategories(h);
    const point: HourlyRateRow = {
      at: h.at,
      perHour: h.perHour,
      byModel: known
        ? Object.fromEntries(
            series.map((s) => [
              s.key,
              Object.hasOwn(amounts, s.model)
                ? amounts[s.model] / 1e6 / (h.seconds / 3600)
                : null,
            ]),
          )
        : blank(),
    };
    const previous = sorted[i - 1];
    // Do not bridge missing hourly records or use forecast-only rows as zero earnings.
    return previous && h.at > previous.at + 3600
      ? [{ at: previous.at + 3600, perHour: null, byModel: blank() }, point]
      : [point];
  });
}

/**
 * What the Earnings per hour By model chart can draw (its empty state):
 * 'ready' when some hour has a model's $ / hr; 'noModels' when the known rates
 * are only base rewards or unlabelled older totals, so there is nothing to
 * split by model; 'noRates' when no hour has a known rate (no tracked time, or
 * coverage gaps), or there are no hours.
 */
export function modelRateState(
  rows: HourlyRateRow[],
  series: { model: string; key: string }[],
): 'ready' | 'noModels' | 'noRates' {
  const known = (row: HourlyRateRow, key: string) => {
    const value = row.byModel[key];
    return typeof value === 'number' && Number.isFinite(value);
  };
  const models = series.filter(
    (s) => s.model !== 'base_reward' && s.model !== UNATTRIBUTED,
  );
  if (rows.some((row) => models.some((s) => known(row, s.key)))) return 'ready';
  return rows.some((row) => series.some((s) => known(row, s.key)))
    ? 'noModels'
    : 'noRates';
}

/** Dollars per tracked hour over a period, as the chart's "Period average"
 * counts it, so each model's average adds up to the combined one. Null when the
 * period's rate is unavailable (no tracked time, or a coverage gap: pass 0). */
export function periodRate(usd: number, trackedSeconds: number) {
  return trackedSeconds > 0 ? usd / (trackedSeconds / 3600) : null;
}

// Use the same confirmed series the forecast continues on screen. Other
// models, base rewards, and unattributed credits must not raise its anchor.
export function cumulativeForModels(
  earnings: ReturnType<typeof modelEarnings>,
  models: string[],
  actual: CumulativePoint[],
): CumulativePoint[] {
  if (!models.length) return [];
  const keys = earnings.series
    .filter((s) => models.includes(s.model))
    .map((s) => s.key);
  return actual.map((p, i) => ({
    at: p.at,
    cumulative:
      p.cumulative == null
        ? null
        : keys.reduce(
            (sum, key) =>
              sum +
              Math.round((earnings.cumulative[i]?.byModel[key] ?? 0) * 1e6),
            0,
          ) / 1e6,
  }));
}
