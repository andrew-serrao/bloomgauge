/**
 * Model scores as pay (Analysis > Best model, 1.62). The first build ranked models by
 * load x list price per million tokens, which is not dollars per hour: GPT OSS, the busiest and
 * cheapest model, scored 5x Gemma while Macs earn about 6x more on Gemma (Andrew, Oct 17). A model's
 * score is now what this Mac is estimated to earn per warm hour at the model's load, priced as
 * "Load now, by model" is (lib/pay-zones.ts rowEstimate: this Mac's own curve, else its class's
 * bin, else the same chip's, else a starting curve), in cents. The load behind each saved reading
 * is the Mac's own mean load when it sends one (1.63), else the old score divided by the model's
 * list-price blend today (native/opportunity_lab.py), which skews readings from before a list
 * price moved.
 *
 * That prices the chart's lines, which are history. The ranking and "Pays now" read the expected
 * pay for the next hour (native/expected_pay.py, lib/expected-pay.ts rankOnExpected) and keep these
 * figures only while it is not heard.
 *
 * No React, so it runs under `node --test`.
 */
import type { ScoreReport } from './model-scores';
import { readManager } from './optimizer-manager';
import { startingCurveFor } from './network-estimate';
import {
  OWN_CLASS_MAX,
  chipRows,
  classBinAt,
  readZonesView,
  rowEstimate,
  viewYardstick,
  yardstickContext,
  zoneTable,
  zonesFor,
} from './pay-zones';

type ZonesView = ReturnType<typeof readZonesView>;
const finite = (v: unknown): v is number =>
  typeof v === 'number' && Number.isFinite(v);

/** Dollars per warm hour on this Mac for a model at a load (active + queued requests per warm Mac), or
 * null: no curve, class row or starting curve covers it. The zones are built once per model.
 * With `served` (the models this Mac serves, priced on its own earnings), any other model priced
 * from this Mac's curve is held to OWN_CLASS_MAX times what Macs like yours earn on it at that
 * load (none where no class row covers it), as the Manager holds a switch it weighs (native/pay_now.py compare, `bound`): a curve from
 * a few hours read GPT-OSS at 8 to 9 cents an hour all day where those Macs earn under 2 (Oct 20).
 * Without it, the curve as it is (the Analysis table's assumption under its line). */
export function payEstimator(
  view: ZonesView,
  served?: readonly string[],
): (model: string, pressure: number) => number | null {
  const table = zoneTable(view.classZones);
  const chip = chipRows(view.classZones, view.cell);
  const { yardstick } = viewYardstick(view, readManager(view.manager), table);
  const starting = (model: string) =>
    startingCurveFor(view.startingCurves, model);
  const context = {
    curves: view.payCurves,
    ...yardstickContext(yardstick),
    cell: view.cell,
    table,
    chip,
    starting,
  };
  const zones = new Map<string, ReturnType<typeof zonesFor>>();
  return (model, pressure) => {
    if (!finite(pressure) || pressure < 0) return null;
    let z = zones.get(model);
    if (!z) {
      z = zonesFor(model, context);
      zones.set(model, z);
    }
    const estimate = rowEstimate(
      model,
      z,
      view.payCurves?.models[model],
      view.payCurves,
      // The load already is a pressure per warm Mac. Demand's join adjustment (load / (warm + 1) for
      // a model this Mac is not serving) needs a warm count the saved history lacks: left out, so a
      // model not served can read a little above "Load now".
      { serving: true, pressure, load: null, warm: null },
      table,
      starting(model),
    );
    if (!estimate || !finite(estimate.usd)) return null;
    if (!served || estimate.basis !== 'own' || served.includes(model))
      return estimate.usd;
    const class_ = classBinAt(model, view.cell, pressure, table);
    // A curve with no class row to corroborate it is no estimate (the Manager does the same).
    return class_ !== null && class_ > 0
      ? Math.min(estimate.usd, OWN_CLASS_MAX * class_)
      : null;
  };
}

/** The load behind one saved reading: the Mac's own mean load where it sends it (1.63), else the
 * old score over the model's list-price blend today (a model with no blend has none). The score
 * alone moves with the list price, so readings from before a price move would read wrong. */
function loadOf(
  row: ScoreReport['history'][number],
  id: string,
  score: number,
  blends: ReadonlyMap<string, number | null>,
): number | null {
  const own = row.loads?.[id];
  if (finite(own) && own >= 0) return own;
  const blend = blends.get(id);
  return blend && finite(blend) && blend > 0 ? score / blend : null;
}

/** The same report with every saved score replaced by estimated cents per hour. A reading's load
 * is the Mac's saved load, else its old score over the model's list-price blend (see loadOf).
 * A reading with no load or no estimate stays a gap. `blend` is cleared, so nothing divides a pay
 * by a price again. */
export function toPay(
  report: ScoreReport,
  estimate: (model: string, pressure: number) => number | null,
): ScoreReport {
  const blends = new Map(report.models.map((m) => [m.id, m.blend]));
  return {
    ...report,
    models: report.models.map((m) => ({ id: m.id, blend: null })),
    history: report.history.map((row) => {
      const scores: Record<string, number> = {};
      for (const [id, score] of Object.entries(row.scores)) {
        const load = loadOf(row, id, score, blends);
        if (load === null) continue;
        const usd = estimate(id, load);
        if (usd !== null && usd >= 0) scores[id] = usd * 100;
      }
      return { at: row.at, scores };
    }),
  };
}

/** The same report with every saved score turned back into the model's load (requests per warm
 * Mac), as toPay reads it. Analysis > Over time draws pay and load from the same readings, so the
 * two lines always cover the same moments. */
export function toLoad(report: ScoreReport): ScoreReport {
  const blends = new Map(report.models.map((m) => [m.id, m.blend]));
  return {
    ...report,
    models: report.models.map((m) => ({ id: m.id, blend: null })),
    history: report.history.map((row) => {
      const scores: Record<string, number> = {};
      for (const [id, score] of Object.entries(row.scores)) {
        const load = loadOf(row, id, score, blends);
        if (load !== null) scores[id] = load;
      }
      return { at: row.at, scores };
    }),
  };
}

/** "8.3¢"; from 10¢ whole cents; under a twentieth of a cent "<0.1¢"; none "0¢". */
export const centsText = (cents: number) =>
  cents >= 9.95
    ? `${Math.round(cents)}¢`
    : cents >= 0.05
      ? `${cents.toFixed(1)}¢`
      : cents > 0
        ? '<0.1¢'
        : '0¢';

/** A band in cents, the unit once at the end: "10–24¢", "0.6–2.2¢", "0–0.3¢", "under 0.1¢"; one
 * figure ("10¢") where both ends read the same. */
export function bandCentsText(low: number, high: number) {
  if (high < 0.05) return 'under 0.1¢';
  const a = low < 0.05 ? '0' : centsText(low).replace('¢', '');
  const b = centsText(high);
  return a === b.replace('¢', '') ? b : `${a}–${b}`;
}
