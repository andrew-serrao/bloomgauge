"use client";
import { useEffect, useState } from "react";
import { distinctLabels } from "@/lib/model-label";
import { Check } from "lucide-react";
import { Button } from "@/components/ui/button";
import { shortModel } from "./shared";
import { DemandSettings, type DemandRules } from "./demand-auto";
import { EXCURSIONS_PER_DAY } from "@/lib/optimizer-manager";
import { ActionRow, FoldRow } from "./std-rows";
import {
  DOWNLOAD_PATH,
  downloadTag,
  postDownload,
  readDownloadView,
  type DownloadView,
} from "@/lib/model-download";
import type { PaidBuild } from "@/lib/paid-builds";
import { PaidBuildNotice } from "./paid-build-notice";

/** GET the Mac's one-model download while the list shows: every 2 s while one runs, else 6 s.
 * 'phone' on the phone listener (404/403: setup is Mac-only), which shows no Download. */
function useModelDownload(active: boolean) {
  const [view, setView] = useState<DownloadView | "phone" | null>(null);
  const running = view !== "phone" && !!view?.running;
  useEffect(() => {
    if (!active || view === "phone") return;
    const control = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    async function read() {
      let again = true;
      try {
        const response = await fetch(DOWNLOAD_PATH, {
          cache: "no-store",
          signal: control.signal,
        });
        if (response.status === 404 || response.status === 403) {
          setView("phone");
          again = false;
          return;
        }
        if (response.ok) {
          const value = readDownloadView(await response.json());
          if (value) setView(value);
        }
      } catch {
        /* Tried again below. */
      } finally {
        if (again && !control.signal.aborted)
          timer = setTimeout(read, running ? 2000 : 6000);
      }
    }
    void read();
    return () => {
      control.abort();
      clearTimeout(timer);
    };
  }, [active, running, view === "phone"]); // eslint-disable-line react-hooks/exhaustive-deps
  return { view: view === "phone" ? null : view, setView };
}

export type PlanModel = {
  id: string;
  name: string;
  available: boolean;
  reason?: string;
  /** False when the model isn't on this Mac yet (its chip is dimmed and can't be picked). */
  downloaded?: boolean;
  /** False when not downloaded and this Mac can't download it (Darkbloom doesn't offer it here). */
  downloadable?: boolean;
  /** Downloaded, but this Mac must serve it once in Manual before the Manager may use it
   * (M5-only models such as Qwen 3.8: native/optimizer.py runtime_proof). */
  needsTrial?: boolean;
};

const sameSet = (a: string[], b: string[]) =>
  a.length === b.length && a.every((id) => b.includes(id));

/** The Manager's plan, edited in place on its card. */
export function OptimizerPlan({
  on,
  excursions = null,
  models,
  currentModel,
  selected,
  onSelected,
  rules,
  onRules,
  savedSelected,
  savedRules,
  onSave,
  onDiscard,
  editable,
  lockedReason,
  busy,
  paidBuilds = [],
}: {
  on: boolean;
  excursions?: boolean | null;
  models: PlanModel[];
  currentModel?: string;
  selected: string[];
  onSelected: (next: string[]) => void;
  rules: DemandRules;
  onRules: (next: DemandRules) => void;
  savedSelected: string[];
  savedRules?: DemandRules;
  onSave: () => void;
  onDiscard: () => void;
  editable: boolean;
  lockedReason: string;
  busy: boolean;
  /** $0 builds in the saved list whose paid build is missing (lib/paid-builds.ts). */
  paidBuilds?: readonly PaidBuild[];
}) {
  const [editing, setEditing] = useState(false);
  // Download from the chip (Andrew, Nov 5): the first tap asks, the second starts it.
  const [asked, setAsked] = useState<string | null>(null);
  const [downloadError, setDownloadError] = useState("");
  const dirty =
    !sameSet(selected, savedSelected) ||
    (!!savedRules && JSON.stringify(rules) !== JSON.stringify(savedRules));
  const download = useModelDownload(editing || dirty);
  const fetchRun = download.view?.run ?? null;
  const fetching = !!download.view?.running;
  async function startDownload(id: string) {
    setAsked(null);
    setDownloadError("");
    try {
      const next = await postDownload({
        action: "start",
        requestId: crypto.randomUUID(),
        model: id,
      });
      if (next) download.setView(next);
    } catch (error) {
      setDownloadError(error instanceof Error ? error.message : String(error));
    }
  }
  const choices: PlanModel[] = [
    ...models,
    ...selected
      .filter((id) => !models.some((m) => m.id === id))
      .map((id) => ({
        id,
        name: id,
        available: false,
        reason: id.startsWith("@combo:")
          ? "A model pair BloomGauge holds"
          : "Not in the current catalog",
      })),
  ];
  // The Manager can hold one model.
  const tooFew = selected.length < 1;
  const confirmTooLong = rules.confirmationMinutes > rules.minRunMinutes;
  const toggle = (id: string) =>
    onSelected(
      selected.includes(id)
        ? selected.filter((m) => m !== id)
        : [...selected, id],
    );
  if (!editing && !dirty) {
    const count =
      savedSelected.length || models.filter((m) => m.available).length;
    return (
      <>
        <PaidBuildNotice swaps={paidBuilds} />
        {/* One row (copy cut, Oct 8; a standard row since 1.62): the evidence switch above says
            whether it moves; what the Manager does is the mode's sub-label and ⓘ (polish 1.62). */}
        <ActionRow
          label="Models the Manager uses"
          line={`${count ? `${count} models` : "Your models"}${
            excursions !== false
              ? ` · at most ${EXCURSIONS_PER_DAY} switches a day`
              : ""
          }`}
          action="Edit"
          actionLabel="Edit the models the Manager uses"
          onAction={() => setEditing(true)}
        />
      </>
    );
  }
  // A dimmed chip only said why on hover; a new user read it as "one model only" (Nov 5).
  const notDownloaded = choices.some(
    (m) =>
      !m.available &&
      m.downloaded === false &&
      m.downloadable !== false &&
      !selected.includes(m.id),
  );
  const needsTrial = choices.some(
    (m) => !m.available && m.needsTrial && !selected.includes(m.id),
  );
  // On the Mac a not-downloaded chip downloads its model; the phone only says so.
  const canDownload = !!download.view;
  const labels = distinctLabels(
    choices.map((m) => m.id),
    shortModel,
  );
  return (
    <div className="optimizer-plan" aria-label="Manager plan">
      <p className="optimizer-plan-label">Models BloomGauge can use</p>
      <div
        className="optimizer-plan-models"
        role="group"
        aria-label="Models BloomGauge can use"
      >
        {choices.map((model) => {
          const label = labels(model.id);
          const chosen = selected.includes(model.id);
          const serving = on && model.id === currentModel;
          const fetchable =
            canDownload &&
            !chosen &&
            !model.available &&
            model.downloaded === false &&
            model.downloadable !== false;
          const tag = downloadTag(fetchRun, model.id);
          if (fetchable)
            return (
              <button
                key={model.id}
                type="button"
                aria-pressed={false}
                className="optimizer-plan-fetch"
                title={model.reason || undefined}
                disabled={fetching}
                onClick={() =>
                  asked === model.id
                    ? void startDownload(model.id)
                    : setAsked(model.id)
                }
              >
                {label}
                <small>
                  {tag ??
                    (asked === model.id ? "tap again to download" : "download")}
                </small>
              </button>
            );
          return (
            <button
              key={model.id}
              type="button"
              aria-pressed={chosen}
              title={
                serving
                  ? "Serving now; stays selected while on"
                  : model.reason || undefined
              }
              disabled={!editable || serving || (!model.available && !chosen)}
              onClick={() => toggle(model.id)}
            >
              {chosen && <Check size={13} aria-hidden="true" />}
              {label}
              {serving && <small>serving</small>}
              {!serving && !chosen && !model.available && (
                <small>
                  {model.needsTrial
                    ? "try in Manual first"
                    : model.downloaded === false
                      ? model.downloadable === false
                        ? "not for this Mac"
                        : "not downloaded"
                      : "unavailable"}
                </small>
              )}
            </button>
          );
        })}
      </div>
      <p className="footnote">The Manager uses only these models.</p>
      {/* While editing: the paid builds still missing from the picks so far. */}
      <PaidBuildNotice
        swaps={paidBuilds.filter((s) => !selected.includes(s.paid))}
      />
      {notDownloaded && (
        <p className="footnote">
          {canDownload
            ? "Models marked download aren’t on this Mac yet. Tap one to download it (often 10–60 minutes); it becomes selectable when done."
            : "Dimmed models aren’t downloaded on this Mac yet. Download them from BloomGauge on your Mac."}
        </p>
      )}
      {needsTrial && (
        <p className="footnote">
          Models marked try in Manual first need a check Darkbloom runs on each Mac. Switch
          to one in Manual and let it serve about 10 minutes; after that the Manager can use it.
        </p>
      )}
      {(downloadError ||
        (fetchRun &&
          (fetchRun.status === "failed" || fetchRun.status === "stopped"))) && (
        <p className="footnote" role="status">
          {downloadError || fetchRun?.detail}
        </p>
      )}
      {!editable && lockedReason && <p className="footnote">{lockedReason}</p>}
      {(dirty || tooFew || confirmTooLong) && editable && (
        <div className="optimizer-plan-save" role="status">
          <span>
            {tooFew
              ? "Choose at least one model."
              : confirmTooLong
                ? "Confirmation time must be no longer than the minimum run."
                : on
                  ? "Applies now; the current model keeps serving."
                  : "Applies when you turn the Manager on."}
          </span>
          <Button
            variant="ghost"
            disabled={busy}
            onClick={() => {
              onDiscard();
              setEditing(false);
            }}
          >
            Discard
          </Button>
          <Button
            variant="outline"
            disabled={busy || tooFew || confirmTooLong}
            onClick={onSave}
          >
            Save changes
          </Button>
        </div>
      )}
      {editing && !dirty && (
        <div className="optimizer-plan-save">
          <span>{editable ? "No unsaved changes." : ""}</span>
          <Button variant="ghost" onClick={() => setEditing(false)}>
            Done
          </Button>
        </div>
      )}
      <FoldRow
        className="optimizer-plan-fine-tune"
        label="Fine-tune limits"
        line="Minimum run, evidence time, memory headroom, moves a day"
      >
        <DemandSettings value={rules} onChange={onRules} disabled={!editable} />
      </FoldRow>
    </div>
  );
}
