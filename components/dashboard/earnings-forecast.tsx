'use client';
import { modelColor } from '@/lib/model-earnings';
import {
  forecastReading,
  type EarningsOutlookModel,
  type ForecastEvaluation,
} from '@/lib/earnings-outlook';
import { caveats, whyLabel, type NetworkView } from '@/lib/macs-like-yours';
import {
  badgeText,
  CANT_RUN,
  estimateLabel,
  forecastEstimate,
  listPriced,
  NONE_LOADED,
  noPayText,
  networkDemandDetail,
  networkDemandLine,
  networkPayDetail,
  networkPayLine,
  networkRateText,
} from '@/lib/network-estimate';
import { requestMacsLikeYours } from './macs-like-yours';
import { money, num, shortModel, plural } from './shared';

function forecastMoney(rate: number | null) {
  if (rate != null && rate > 0 && rate < 0.001) return '<$0.001';
  if (rate != null && rate < 0 && rate > -0.001) return '−<$0.001';
  return money(rate);
}
const time = (at: number | null | undefined) =>
  at == null
    ? 'Unknown'
    : new Date(at * 1000).toLocaleTimeString([], {
        hour: 'numeric',
        minute: '2-digit',
      });
const date = (at: number | null | undefined) =>
  at == null
    ? 'Unknown'
    : new Date(at * 1000).toLocaleString([], {
        month: 'short',
        day: 'numeric',
        hour: 'numeric',
        minute: '2-digit',
      });
export function EarningsForecastView({
  models,
  selected,
  onSelect,
  now,
  stale,
  evaluation,
  persistence,
  onHistory,
  network,
}: {
  models: EarningsOutlookModel[];
  selected: EarningsOutlookModel | undefined;
  onSelect: (model: string) => void;
  now: number;
  stale: boolean;
  evaluation?: ForecastEvaluation;
  persistence?: string;
  onHistory: () => void;
  /** The Macs like yours view, for models this Mac has no forecast on (display only). */
  network: NetworkView | null;
}) {
  // Only where this Mac has no next-hour rate: the strongest other figure, naming its source
  // (lib/network-estimate.ts). It never replaces or feeds this Mac's forecast.
  const estimate = (m: EarningsOutlookModel) =>
    forecastEstimate(m, network, now, stale);
  const selectedReading = selected
    ? forecastReading(selected, now, stale)
    : null;
  const se = selected ? estimate(selected) : null;
  const weekend = [0, 6].includes(new Date(now * 1000).getDay());
  const anyNetwork = models.some((m) => !!estimate(m));
  const f = selectedReading?.forecast;
  const score = evaluation?.models.find((m) => m.model === selected?.model);
  const max = Math.max(
    0.001,
    ...models.map((m) => Math.max(0, forecastReading(m, now, stale).rate ?? 0)),
  );
  return (
    <>
      <p className="outlook-intro">
        An experimental one-hour baseline for each model, if already warm and
        kept ready on this Mac. Recent paid ¢/h and whole historical hours
        include quiet periods. These estimates do not yet predict changes in
        demand.
        {anyNetwork &&
          ' Where this Mac has too little history on a model, an estimate from other sources shows instead, marked with where it comes from. It is not this Mac’s forecast.'}
      </p>
      <div className="outlook-body forecast-body">
        <div className="outlook-comparison">
          <div
            className="outlook-models"
            aria-label="Next-hour model forecasts"
          >
            {models.map((model) => {
              const r = forecastReading(model, now, stale),
                p = r.forecast,
                e = estimate(model),
                evidence = p
                  ? `${plural(p.support.completedHours, 'complete hour')} · ${plural(p.support.distinctDates, 'date')}`
                  : 'Awaiting forecast evidence';
              return (
                <button
                  key={model.model}
                  type="button"
                  className={`outlook-model ${r.rate != null ? 'supported' : 'limited'}${e ? ' network' : ''}`}
                  aria-pressed={selected?.model === model.model}
                  onClick={() => onSelect(model.model)}
                >
                  <span className="outlook-model-name">
                    <i style={{ background: modelColor(model.model) }} />
                    <strong>{shortModel(model.model)}</strong>
                    {model.serving && <small>Serving</small>}
                  </span>
                  <span className="outlook-rate">
                    {e && !e.pay ? (
                      <small className="outlook-no-rate">
                        {e.noPay === 'no-fit' ? CANT_RUN : 'No estimate yet'}
                      </small>
                    ) : (
                      <>
                        <strong>
                          {networkRateText(e, money) ?? forecastMoney(r.rate)}
                        </strong>
                        <small> / hr</small>
                      </>
                    )}
                  </span>
                  <span className="outlook-bar" aria-hidden="true">
                    <i
                      style={{
                        width: `${r.rate == null ? 0 : (Math.max(0, r.rate) / max) * 100}%`,
                        background: modelColor(model.model),
                      }}
                    />
                  </span>
                  <span className="outlook-quality">
                    {e?.pay ? (
                      <>
                        <b className="network-badge">{badgeText(e.pay)}</b>
                        {networkPayLine(e.pay, money)}
                      </>
                    ) : e?.noPay === 'no-fit' ? (
                      `${CANT_RUN}${e.why && whyLabel[e.why] ? `: ${whyLabel[e.why]}` : ''}`
                    ) : e ? (
                      noPayText(e)
                    ) : (
                      r.label
                    )}
                    {!model.eligible && !model.serving
                      ? ' · Not currently eligible'
                      : ''}
                  </span>
                  {e ? (
                    <span className="outlook-evidence">
                      {e.demand && (
                        <span className="outlook-network-line">
                          {networkDemandLine(e.demand, num)}
                        </span>
                      )}
                      <span>
                        This Mac: {r.label} · {evidence}
                      </span>
                    </span>
                  ) : (
                    <span className="outlook-evidence">
                      {p?.origin != null
                        ? `${time(p.origin)}–${time(r.end)} · `
                        : ''}
                      {evidence}
                    </span>
                  )}
                </button>
              );
            })}
          </div>
        </div>
        {selected && selectedReading && (
          <div
            className="outlook-focus forecast-focus"
            tabIndex={-1}
            aria-label="Selected model forecast"
          >
            <div className="outlook-focus-heading">
              <div>
                <span className="eyebrow">ONE-HOUR OUTLOOK</span>
                <h3>{shortModel(selected.model)}</h3>
              </div>
              <strong
                className={se ? 'network-rate' : undefined}
                style={se ? undefined : { color: modelColor(selected.model) }}
              >
                {networkRateText(se, money) ??
                  forecastMoney(selectedReading.rate)}
                <small> / hr</small>
              </strong>
            </div>
            {se ? (
              <div className="forecast-status network">
                {se.pay ? estimateLabel(se.pay) : noPayText(se)}
              </div>
            ) : (
              <div
                className={`forecast-status ${selectedReading.saved || selectedReading.expired ? 'saved' : ''}`}
              >
                {selectedReading.label}
              </div>
            )}
            {se && (
              <div className="network-estimate">
                {se.pay ? (
                  <p>
                    {networkPayDetail(
                      se.pay,
                      shortModel(selected.model),
                      money,
                      num,
                    )}
                  </p>
                ) : se.noPay === 'no-fit' ? (
                  <p>
                    {CANT_RUN}
                    {se.why && whyLabel[se.why]
                      ? `: this model ${whyLabel[se.why]}.`
                      : '.'}
                  </p>
                ) : se.noPay === 'none-loaded' ? (
                  <p>
                    {NONE_LOADED}, and no other network, starting-curve or older
                    figure has it yet.
                  </p>
                ) : (
                  <p>
                    No network, starting-curve or older figure has this model
                    yet.
                  </p>
                )}
                {se.demand && (
                  <p>{networkDemandDetail(se.demand, num, weekend)}</p>
                )}
                <ul className="mly-caveats">
                  {se.pay && listPriced(se.pay) && <li>{caveats.listPrice}</li>}
                  {se.pay && listPriced(se.pay) && <li>{caveats.newcomer}</li>}
                  {se.demand?.spike && <li>{caveats.spike}</li>}
                  <li>
                    Network demand is how busy this model is across Darkbloom,
                    not proof that this Mac would get its work.
                  </li>
                </ul>
                <button
                  type="button"
                  className="text-link"
                  onClick={() => requestMacsLikeYours(selected.model)}
                >
                  See Macs like yours on this model →
                </button>
              </div>
            )}
            {se && (
              <p className="forecast-local">
                <strong>This Mac: {selectedReading.label}.</strong>
              </p>
            )}
            {!se && f?.origin != null && (
              <p className="forecast-window">
                {selectedReading.upcoming ? 'Starts ' : ''}
                {time(f.origin)}–{time(selectedReading.end)} ·{' '}
                {new Date(f.origin * 1000).toLocaleDateString([], {
                  month: 'short',
                  day: 'numeric',
                })}{' '}
                · local time
              </p>
            )}
            <p>
              {selectedReading.expired
                ? 'This forecast’s hour has ended. Waiting for a new forecast; the old value is not extended into a new hour.'
                : selectedReading.reason}
            </p>
            {selectedReading.saved && (
              <p className="notice">
                Showing the saved forecast for its original time window while
                fresh readings return.
              </p>
            )}
            {f && (
              <>
                {!se && <p className="forecast-assumption">{f.assumption}</p>}
                {f.uncertainty.lower != null && f.uncertainty.upper != null && (
                  <div className="forecast-spread">
                    <span>Historical hourly spread</span>
                    <strong>
                      {forecastMoney(f.uncertainty.lower)}–
                      {forecastMoney(f.uncertainty.upper)} <small>/ hr</small>
                    </strong>
                    <p>{f.uncertainty.label}</p>
                  </div>
                )}
                <details className="outlook-details">
                  <summary>Evidence behind this outlook</summary>
                  <dl className="forecast-evidence-grid">
                    <div>
                      <dt>Complete hours</dt>
                      <dd>{num(f.support.completedHours)}</dd>
                    </div>
                    <div>
                      <dt>Recorded dates</dt>
                      <dd>{num(f.support.distinctDates)}</dd>
                    </div>
                    <div>
                      <dt>Demand observed</dt>
                      <dd>{date(f.demandAsOf)}</dd>
                    </div>
                    <div>
                      <dt>Paid history through</dt>
                      <dd>{date(f.paidEvidenceThrough)}</dd>
                    </div>
                  </dl>
                  <p className="small muted">
                    {f.basis === 'recent_paid_persistence'
                      ? `Based on ${f.support.recentCompleteMinutes} complete paid minutes, including verified idle time.`
                      : 'Based on complete historical hours on this Mac, without an unproven demand multiplier.'}
                  </p>
                  <div className="forecast-accuracy">
                    <strong>Accuracy tracking</strong>
                    <p>
                      {score?.windows
                        ? `${num(score.windows)} completed forecast hours · average absolute error ${forecastMoney(score.maeUSDPerHour)} / hr.`
                        : persistence === 'versioned_local_journal'
                          ? 'Forecasts are being saved before their outcomes. No complete scored hour for this model yet.'
                          : 'Accuracy tracking is starting; no scored hours yet.'}
                    </p>
                    {score != null && (
                      <p>
                        {num(score.censoredWindows)} interrupted or incomplete
                        hours excluded · {num(score.pendingWindows)} awaiting
                        outcomes. Unselected models have no assumed earnings.
                      </p>
                    )}
                    <p>
                      {evaluation?.creditOutcomeStatus ??
                        'Later credit corrections can change scored outcomes; the original forecast stays fixed.'}
                    </p>
                  </div>
                  <p className="small muted">
                    {f.validation.retrospectiveEvidence}
                  </p>
                  <p className="small muted">
                    {f.validation.creditAvailability}
                  </p>
                  {f.historicalFallback.usdPerWarmHour != null &&
                    selectedReading.rate == null && (
                      <p className="small muted">
                        Historical observation:{' '}
                        {forecastMoney(f.historicalFallback.usdPerWarmHour)} /
                        warm hr across {num(f.historicalFallback.observedHours)}{' '}
                        complete hours. This is not a supported forecast.
                      </p>
                    )}
                </details>
              </>
            )}
            <button type="button" className="text-link" onClick={onHistory}>
              Explore observed earnings by demand →
            </button>
          </div>
        )}
      </div>
      <div className="outlook-optimizer-note">
        <strong>Forecasts are being evaluated</strong>
        <p>
          These estimates are advisory. The Manager continues to use its
          existing paid-work checks; a new forecast must prove useful against
          actual future earnings before it can guide automatic switches.
        </p>
      </div>
    </>
  );
}
