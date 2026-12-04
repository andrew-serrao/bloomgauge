'use client';
// What pays now (redesign pass 2, spec §4 "What pays now"): the home's answer to "which model
// pays best right now", then "Pays now, by model": the best five models and the one this Mac
// serves as ranked ranges (Andrew, Oct 27: C1, in place of the curve's lines), then Compare
// models ›. Built on Analysis › Models' own readings (usePayNow: ranked on each model's expected
// pay, the figure "Load now, by model" shows), so the sentence, the ranges and every number match
// "Which model pays best" exactly. Under the answer, the load line moved here from the old Pulse (spec §4): "Load 0.14 ·
// 0.5× usual" for the model this Mac serves, Model demand's own reading.
import { SourceTag } from './source-tag';
import { bandText } from '@/lib/expected-pay';
import { centsText } from '@/lib/model-pay';
import { approx } from '@/lib/approx';
import { NOW_AVERAGE, hasScore } from '@/lib/model-scores';
import {
  pulseDemandView,
  pulseLoadTitle,
  PULSE_LOAD_TOP,
} from '@/lib/earnings-pulse';
import { pressureText } from '@/lib/pay-zones';
import { timesUsual } from '@/lib/glossary';
import { CompareByLoadLink } from './compare-by-load-link';
import { modelLoadNow, useDemandHistory } from './demand-history';
import { useHourlyLoads } from './use-hourly-loads';
import { PAYS_NOW_TITLE, usePayNow } from './model-scores';
import { PaysNowRanges } from './pay-ranges';
import { InfoTip } from './info-tip';
import { useAppNavigation } from './app-navigation';
import { useNetworkCounts } from './use-network-counts';
import { overviewLine } from '@/lib/network-counts';
import { PRIVACY_TARGET } from '@/lib/privacy';
import { PaidBuildNotice, useManagerList } from './paid-build-notice';
import './home.css';

export function WhatPaysNow({
  enabled,
  paused,
}: {
  /** The home is on screen. */
  enabled: boolean;
  paused: boolean;
}) {
  // The ranking on the expected pay, as Models shows it.
  const pay = usePayNow(enabled, paused, '1d', NOW_AVERAGE);
  // What this Mac's shared detailed usage data feeds (lib/network-counts.ts), under the load line.
  const shared = overviewLine(useNetworkCounts());
  const { navigate } = useAppNavigation();
  // The Manager list: a $0 build without its paid build, and rows the Manager can't choose.
  const list = useManagerList(enabled, paused);
  const { base, rank, label, error, expected, expectedError } = pay;
  const top = rank.find(hasScore);
  const yours = rank.find((r) => r.serving);
  // Its range where the expected pay is heard ("10–24¢/h"), else the figure.
  const rate = (id: string, cents: number) => {
    const e = expected?.get(id);
    return `${e ? bandText(e) : approx(centsText(cents))}/h`;
  };
  // Where that figure comes from (lib/estimate-source.ts).
  const tag = (id: string, cents: number) => {
    const e = expected?.get(id);
    return e ? <SourceTag source={e} title={`${label(id)} · ${rate(id, cents)}`} /> : null;
  };
  // Load for the serving model: the Model demand card's own reading (same history, same usual at
  // this hour), so the app shows one Load number (glossary, Andrew Oct 6). A pair has no single
  // Load, as before.
  const serving = rank.filter((r) => r.serving);
  const loadModel = serving.length === 1 ? serving[0].id : null;
  const loadOn = enabled && !!loadModel;
  const loadDay = useDemandHistory(
    loadModel ? '24h' : null,
    60000,
    paused,
    loadOn,
  );
  const loadWeek = useDemandHistory(
    loadModel ? '7d' : null,
    30 * 60000,
    paused,
    loadOn,
  );
  // Until this Mac has a week of its own readings, the usual at this hour comes from the
  // network's hourly series (shared with Model demand), so "× usual" shows from the first minute.
  const hourly = useHourlyLoads(paused, loadOn);
  const loadNow = loadOn
    ? modelLoadNow(loadDay.data, loadWeek.data, loadModel, hourly)
    : null;
  const demand = pulseDemandView(
    loadNow,
    PULSE_LOAD_TOP,
    null,
    Date.now() / 1000,
  );
  // "Load 0.14 · 0.5× usual" (glossary: Load and ×usual, the card's number format).
  const loadText = demand ? `Load ${pressureText(demand.load)}` : '';
  const usualText = demand?.ratio != null ? timesUsual(demand.ratio) : null;
  return (
    <section className="panel std-card home-pays" aria-label="What pays now">
      <h2 className="std-card-title">
        What pays now
        <InfoTip label="About what pays now">
          What each model pays this Mac now, from what it was paid lately, else
          what Macs like yours are paid on it (their real pay where enough
          share it, else priced by tokens). The same
          numbers as Analysis › Models.
        </InfoTip>
      </h2>
      {!base ? (
        <p className="home-empty">{error || 'Loading…'}</p>
      ) : !top ? (
        <p className="home-empty">
          {/* Not heard yet is not "nothing to stand on". */}
          {expected
            ? 'Fills in about 12 minutes after Darkbloom connects.'
            : expectedError || 'Loading…'}
        </p>
      ) : (
        <p className="home-pays-answer">
          <strong>
            {label(top.id)} pays best now, {rate(top.id, top.score)}
          </strong>{' '}
          {tag(top.id, top.score)}.
          {top.serving ? (
            ' You’re serving it.'
          ) : yours ? (
            <>
              {` You’re serving ${label(yours.id)}`}
              {yours.score === null ? (
                ''
              ) : (
                <>
                  , {rate(yours.id, yours.score)} {tag(yours.id, yours.score)}
                </>
              )}
              .
            </>
          ) : (
            ''
          )}
        </p>
      )}
      {demand && (
        <p className="home-pays-load" title={loadTitle(loadNow?.usualFrom)}>
          {label(loadModel!)}: {loadText}
          {usualText && <> · {usualText}</>}
        </p>
      )}
      {shared && (
        <p className="home-pays-shared">
          {shared}{' '}
          <button type="button" className="text-link" onClick={() => navigate(PRIVACY_TARGET)}>
            Privacy →
          </button>
        </p>
      )}
      {list?.on && (
        <PaidBuildNotice
          swaps={list.paidBuilds}
          action={{
            label: 'Edit the list →',
            onClick: () => navigate('now#controls'),
          }}
        />
      )}
      {base && (
        <div
          className="home-pays-chart"
          role="group"
          aria-label={PAYS_NOW_TITLE}
        >
          <h3>{PAYS_NOW_TITLE}</h3>
          <PaysNowRanges pay={pay} list={list} />
        </div>
      )}
      <CompareByLoadLink model={yours?.id ?? null} />
    </section>
  );
}

/** The hover on the load line: Load's own words (lib/earnings-pulse.ts), without the old Pulse
 * arc's last sentence, since this line has no arc. */
const loadTitle = (from?: 'own' | 'network' | null) =>
  pulseLoadTitle(from).replace(/ Outer arc: [^.]*\.$/, '');
