// Another screen asks Analysis to open Best model on its best-at-each-load table, on a model
// if it has one (the model demand tile and the earnings outlook link here). Same pattern as
// optimizer-details-intent.ts: a pending request survives until the Analysis page
// is mounted, and an event wakes it when it already is. The caller also navigates:
//
//   requestAnalysisCompare(model);
//   navigate('history'); // the Analysis page keeps its old id
export const ANALYSIS_COMPARE_EVENT = 'bloom:analysis-compare';

export type AnalysisCompareRequest = {
  /** The model to show among the table's columns; null: just open the table. */
  model: string | null;
};

let requested: AnalysisCompareRequest | null = null;

export function requestAnalysisCompare(model: string | null = null) {
  requested = { model: model && model.length <= 512 ? model : null };
  window.dispatchEvent(new Event(ANALYSIS_COMPARE_EVENT));
}

/** The pending request, once: null when there is none (or it was already taken). */
export function consumeAnalysisCompare(): AnalysisCompareRequest | null {
  const value = requested;
  requested = null;
  return value;
}
