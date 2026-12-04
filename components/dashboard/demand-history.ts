"use client";
// The network demand history (/api/network/models) for the Model demand card and the Pulse's
// Load line. One copy of each range serves both, so the two show the same Load from the same
// reading (glossary, Andrew Oct 6: one Load number). Before this, the Pulse read one live
// 15-second capacity snapshot against a 30-day usual and the card the last 10 minutes against
// the last 7 days at this hour: "1.3× usual" on the Pulse while the card's dot sat below usual.
import { useEffect, useState, useSyncExternalStore } from "react";
import { startChartPolling } from "@/lib/chart-polling";
import { loadReading } from "@/lib/model-load";
import { refreshGeneration } from "@/lib/refresh-signal";
import { usePageVisible } from "@/lib/use-page-visibility";
import { useScreenActive } from "./app-navigation";
import { bounds } from "./shared";

export type DemandPoint = {
  at: number;
  load: number | null;
  pressure?: number | null;
  warm?: number | null;
};
export type DemandModel = {
  id: string;
  averageLoad: number;
  chart: DemandPoint[];
};
export type DemandHistory = {
  models: DemandModel[];
  bucketSeconds: number;
  to?: number;
};

async function loadHistory(preset: string, signal: AbortSignal) {
  const b = bounds({ preset });
  const response = await fetch(
    `/api/network/models?from=${b.start}&to=${b.end}`,
    { signal, cache: "no-store" },
  );
  if (!response.ok)
    throw new Error(`Demand history is unavailable (${response.status}).`);
  const next = (await response.json()) as DemandHistory;
  if (
    !next ||
    !Array.isArray(next.models) ||
    !next.models.every(
      (m) => m && typeof m.id === "string" && Array.isArray(m.chart),
    )
  )
    throw new Error("Demand history returned an incomplete response.");
  return next;
}

// The newest copy of each range, and the request that is fetching it. A card's abort stops
// only its own wait; "Refresh now" makes an older request stale.
const saved = new Map<string, DemandHistory>();
const requests = new Map<
  string,
  { at: number; generation: number; value: Promise<DemandHistory> }
>();
const listeners = new Set<() => void>();
let version = 0;
const subscribe = (listener: () => void) => {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
};
const snapshot = () => version;

function sharedHistory(preset: string, ttlMs: number, signal: AbortSignal) {
  const now = Date.now(),
    generation = refreshGeneration(),
    last = requests.get(preset);
  let value =
    last && now - last.at < ttlMs && last.generation === generation
      ? last.value
      : null;
  if (!value) {
    const entry = {
      at: now,
      generation,
      value: loadHistory(preset, AbortSignal.timeout(15000)),
    };
    requests.set(preset, entry);
    value = entry.value;
    value.then(
      (next) => {
        saved.set(preset, next);
        version += 1;
        listeners.forEach((listener) => listener());
      },
      () => {
        if (requests.get(preset) === entry) requests.delete(preset);
      },
    );
  }
  const shared = value;
  return new Promise<DemandHistory>((resolve, reject) => {
    if (signal.aborted) return reject(signal.reason);
    signal.addEventListener("abort", () => reject(signal.reason), {
      once: true,
    });
    shared.then(resolve, reject);
  });
}

/** One network-demand range, polled while a card that reads it is on screen (null: not
 * needed). Every card reading the same range sees the same copy. */
export function useDemandHistory(
  preset: string | null,
  intervalMs: number,
  paused: boolean,
  enabled = true,
) {
  useSyncExternalStore(subscribe, snapshot, snapshot);
  const [failure, setFailure] = useState<{
    preset: string;
    message: string;
  } | null>(null);
  const active = useScreenActive();
  const pageVisible = usePageVisible();
  const data = preset == null ? null : (saved.get(preset) ?? null);
  const have = data != null;
  useEffect(() => {
    if (
      preset == null ||
      !enabled ||
      !active ||
      !pageVisible ||
      (paused && have)
    )
      return;
    return startChartPolling({
      load: (signal) =>
        sharedHistory(preset, Math.max(1000, intervalMs - 5000), signal),
      onValue: () => setFailure(null),
      onError: (e) => setFailure({ preset, message: e.message }),
      intervalMs,
      repeat: !paused,
    });
    // `have` only gates the first load while paused, as before.
  }, [preset, paused, active, pageVisible, intervalMs, enabled]);
  return {
    data,
    error: failure?.preset === preset ? failure.message : "",
  };
}

/** Load for one model, as the Model demand card reads it: requests per warm Mac now (the last
 * few minutes of the day's history, lib/model-load.ts NOW_SECONDS), against the usual at this
 * hour over the last 7 days. The card's rows read the same helper (lib/model-load.ts), so the
 * two never differ. */
export const modelLoadNow = loadReading;
