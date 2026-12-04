// One more model from the Manager's model list (Andrew, Nov 5: "Should not need to go to
// terminal for this"). The Mac runs in-app setup's own download step
// (native/darkbloom_setup.py fetch_*): `darkbloom models download <id>`, its disk check and
// resume. Mac only: the phone gets 404 and shows no Download.

export const DOWNLOAD_PATH = "/api/darkbloom-setup/download";
export const DOWNLOAD_ACTION = "darkbloom-download";

export type DownloadRun = {
  id: string;
  model: string;
  name: string;
  status: "working" | "done" | "failed" | "stopped";
  detail: string | null;
  progress: number | null;
  etaSeconds: number | null;
  error: string | null;
};
export type DownloadView = {
  running: boolean;
  run: DownloadRun | null;
  reason: string | null;
};

type R = Record<string, unknown>;
const record = (v: unknown): v is R =>
  !!v && typeof v === "object" && !Array.isArray(v);
const num = (v: unknown): number | null =>
  typeof v === "number" && Number.isFinite(v) ? v : null;
const str = (v: unknown): string | null => (typeof v === "string" ? v : null);
const STATUSES = ["working", "done", "failed", "stopped"] as const;

export function readDownloadView(value: unknown): DownloadView | null {
  if (!record(value) || typeof value.running !== "boolean") return null;
  const r = value.run;
  let run: DownloadRun | null = null;
  if (
    record(r) &&
    typeof r.id === "string" &&
    typeof r.model === "string" &&
    (STATUSES as readonly unknown[]).includes(r.status)
  )
    run = {
      id: r.id,
      model: r.model,
      name: str(r.name) ?? r.model,
      status: r.status as DownloadRun["status"],
      detail: str(r.detail),
      progress: num(r.progress),
      etaSeconds: num(r.etaSeconds),
      error: str(r.error),
    };
  return { running: value.running, run, reason: str(value.reason) };
}

/** The chip's small tag while its model downloads, or after it stopped. */
export function downloadTag(
  run: DownloadRun | null,
  model: string,
): string | null {
  if (!run || run.model !== model) return null;
  if (run.status === "working")
    return run.progress != null && run.progress > 0
      ? `downloading ${Math.floor(run.progress * 100)}%`
      : "downloading…";
  if (run.status === "failed") return "download failed";
  if (run.status === "stopped") return "download stopped";
  return null;
}

export async function postDownload(
  body:
    | { action: "start"; requestId: string; model: string }
    | { action: "cancel"; requestId: string },
  fetcher: typeof fetch = fetch,
): Promise<DownloadView | null> {
  const response = await fetcher(DOWNLOAD_PATH, {
    method: "POST",
    cache: "no-store",
    headers: {
      "Content-Type": "application/json",
      "X-Bloom-Action": DOWNLOAD_ACTION,
    },
    body: JSON.stringify(body),
    signal: AbortSignal.timeout(20000),
  });
  let result: unknown = null;
  try {
    result = await response.json();
  } catch {
    /* No body. */
  }
  if (!response.ok)
    throw Error(
      record(result) && typeof result.error === "string"
        ? result.error
        : "BloomGauge couldn’t start the download. Try again.",
    );
  return readDownloadView(result);
}
