"use client";
import {
  ladderLines,
  MISS_NOTE,
  OTHER_FIGURES,
  OTHER_FIGURES_FOOT,
  type OtherFigure,
  stepInfo,
  stepTitle,
  tagLabel,
  tagText,
  type StepInput,
} from "@/lib/estimate-source";
import { stepTwoNote } from "@/lib/network-counts";
import { InfoTip } from "./info-tip";
import { useNetworkCounts } from "./use-network-counts";

/** Signal bars: `bars` of 4 filled (4 = most accurate). */
export function SourceBars({ bars, label }: { bars: number; label?: string }) {
  return (
    <svg
      className="source-bars"
      width="15"
      height="14"
      viewBox="0 0 15 14"
      aria-hidden={label ? undefined : true}
      aria-label={label}
    >
      {label && <title>{label}</title>}
      {[5, 8, 11, 14].map((h, i) => (
        <rect
          key={h}
          x={i * 4}
          y={14 - h}
          width="3"
          height={h}
          rx="1"
          className={i < bars ? "on" : "off"}
        />
      ))}
    </svg>
  );
}

/**
 * The estimate source tag (lib/estimate-source.ts): bars and a short name beside any model's pay
 * estimate; a tap opens the four steps, the one in use and each step's typical miss. `title`
 * heads the detail ("Qwen 3.8 27B · 0.3–5.3¢/h").
 */
export function SourceTag({
  source,
  title,
  className = "",
}: {
  source: StepInput;
  title?: string;
  className?: string;
}) {
  const info = stepInfo(source);
  const network = useNetworkCounts();
  return (
    <InfoTip
      label={tagLabel(source)}
      className={`source-tag source-step-${info.step} ${className}`}
      trigger={
        <>
          <SourceBars bars={info.bars} />
          <span className="source-tag-words">{tagText(source)}</span>
        </>
      }
    >
      {title && <span className="source-detail-sub">{title}</span>}
      <strong className="source-detail-title">{stepTitle(source)}</strong>
      <span className="source-ladder">
        {ladderLines(source).map((l) => (
          <span key={l.step} className={`source-line is-${l.state}`}>
            <SourceBars bars={l.bars} />
            <span>
              <b>
                {l.step} · {l.name}
              </b>{" "}
              · typically off by {l.miss}
              <br />
              <span className="source-note">
                {l.note}
                {l.step === 2 && stepTwoNote(network, l.state) && (
                  <> {stepTwoNote(network, l.state)}</>
                )}
              </span>
            </span>
          </span>
        ))}
      </span>
      <span className="source-detail-foot">{MISS_NOTE}</span>
    </InfoTip>
  );
}

/** The bars alone, where a row has no room for the tag (a table cell, a list row's summary); the
 * row's details carry the full SourceTag. */
export function SourceBarsMark({ source }: { source: StepInput }) {
  const info = stepInfo(source);
  return (
    <span className={`source-mark source-step-${info.step}`}>
      <SourceBars bars={info.bars} label={tagLabel(source)} />
    </span>
  );
}

/** A Control estimate's source (lib/mode-confirm.ts EstimateSource): the tag for a ladder step,
 * plain words for the fallbacks (this Mac's forecast or past pay), nothing for none. */
export function ModelSourceTag({
  source,
  title,
}: {
  source: StepInput | "forecast" | "past" | null | undefined;
  title?: string;
}) {
  if (!source) return null;
  if (source === "forecast" || source === "past")
    return (
      <small className="source-fallback">
        {source === "forecast" ? "your forecast" : "your past pay"}
      </small>
    );
  return <SourceTag source={source} title={title} className="align-end" />;
}

/** The tag on a figure that is not a "pays now" estimate (lib/estimate-source.ts OTHER_FIGURES):
 * a load curve or top speed, with no bars, since it is not a ladder step. */
export function OtherFigureTag({
  kind,
  title,
  className = "",
}: {
  kind: OtherFigure;
  title?: string;
  className?: string;
}) {
  const f = OTHER_FIGURES[kind];
  return (
    <InfoTip
      label={`${f.tag}: not the estimate for now`}
      className={`source-tag source-other ${className}`}
      trigger={<span className="source-tag-words">{f.tag}</span>}
    >
      {title && <span className="source-detail-sub">{title}</span>}
      <strong className="source-detail-title">{f.title}</strong>
      <span className="source-line">{f.how}</span>
      <span className="source-detail-foot">{OTHER_FIGURES_FOOT}</span>
    </InfoTip>
  );
}
