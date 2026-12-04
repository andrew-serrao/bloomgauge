'use client';
import { memo, useId } from 'react';
import { modelColor } from '@/lib/model-earnings';
import { pressureText, type ZoneLevels } from '@/lib/pay-zones';
import { timesUsual } from '@/lib/glossary';
import {
  basisText,
  costFor,
  curveZones,
  HOLDS,
  level,
  loadedNote,
  markValues,
  minutesText,
  payAt,
  payAtClamped,
  paybackMinutes,
  rangeAt,
  signed,
  signedPerHour,
  perHour,
  STEPS,
  stepIndex,
  usd,
  warningsFor,
  zoneNow,
  type CostInputs,
  type Mode,
  type PayCurve,
  type Rule,
  type RuleModel,
  type RuleSim,
} from '@/lib/switch-rules';
import { ZoneBar, ZoneTicks } from './pay-zone-bar';
import { InfoTip } from './info-tip';
import { OtherFigureTag } from './source-tag';


export type WeekState = 'loading' | 'missing' | 'ok';

const clock = (at: number) =>
  new Date(at * 1000).toLocaleTimeString([], {
    hour: 'numeric',
    minute: '2-digit',
  });
const shortDate = (at: number) =>
  new Date(at * 1000).toLocaleDateString('en-US', {
    month: 'short',
    day: 'numeric',
  });

/** What the engine says this rule is doing now, in a few words. */
function stateLine(m: RuleModel, holdUntil: number | null, now: number) {
  if (holdUntil != null && holdUntil > now)
    return `Paused until ${clock(holdUntil)}`;
  if (m.stateText) return m.stateText;
  switch (m.state) {
    case 'building':
      return 'Load is above the switch point; waiting for it to hold';
    case 'armed':
      return 'Switching after the final check';
    case 'away':
      return 'Running now on your rule';
    case 'blocked':
      return m.why ?? 'Waiting';
    default:
      return null;
  }
}

/** One model on Switch rules: allowed or off, its demand bar with the switch and return points,
 * the sliders and hold, a small calculator, what the switch cost is made of, and warnings
 * (each with at most one fix; none stops a save). */
export const SwitchRuleRow = memo(function SwitchRuleRow({
  model,
  rule,
  name,
  home,
  curve,
  homeUsd,
  levels,
  costInputs,
  homePressure,
  sim,
  week,
  mode,
  tripsPerDay,
  spike,
  blocker,
  locked,
  holdUntil,
  onChange,
}: {
  model: RuleModel;
  rule: Rule;
  /** Short display names: this model's and home's. */
  name: string;
  home: string;
  curve: PayCurve | null;
  homeUsd: number | null;
  /** Fair / Good / Great in $/h: Model demand's yardstick (lib/pay-zones.ts viewYardstick). */
  levels: ZoneLevels | null;
  costInputs: CostInputs;
  homePressure: number | null;
  sim: RuleSim | null;
  week: WeekState;
  mode: Mode;
  tripsPerDay: number;
  /** The Manager's demand-spike lane runs in this build: its point and 2× note show. */
  spike: boolean;
  /** Why this model can't get a rule here (not downloaded, in the home pair…). */
  blocker: string | null;
  /** Saving, or this device can't change rules. */
  locked: boolean;
  holdUntil: number | null;
  onChange: (id: string, patch: Partial<Rule>) => void;
}) {
  const id = useId();
  const now = Date.now() / 1000;
  const thr = rule.switchAt,
    back = rule.backBelow;
  const ti = stepIndex(thr),
    bi = stepIndex(back);
  const est = payAt(curve, thr);
  const range = rangeAt(curve, thr);
  const gain = est != null && homeUsd != null ? est - homeUsd : null;
  const c = costFor(model.cost, costInputs, {
    pay: est ?? (curve ? payAtClamped(curve, thr) : 0),
    homePay: homeUsd ?? 0,
    pressure: thr,
    homePressure,
  });
  const pb = gain != null ? paybackMinutes(c.total, gain) : null;
  const zone = zoneNow(curve, levels, model.pressureNow);
  const off = !rule.allowed;
  const marks = {
    switchAt: thr,
    backBelow: back,
    manager:
      spike && model.managerPoint?.active !== false
        ? (model.managerPoint?.switchAt ?? null)
        : null,
  };
  const disabled = locked || (!!blocker && off);
  const warnings =
    rule.allowed && !blocker
      ? warningsFor({
          rule,
          name,
          home,
          curve,
          homeUsd,
          cost: curve ? c.total : null,
          sim,
          mode,
          managerPoint: spike ? model.managerPoint : null,
          failureChance: model.cost.failureChance,
          tripsPerDay,
          darkMinutes: costInputs.darkMinutes,
        })
      : [];
  const state = rule.allowed ? stateLine(model, holdUntil, now) : null;
  const change = (patch: Partial<Rule>) => onChange(model.id, patch);
  const firstJob =
    model.cost.firstJobSource === 'own'
      ? `${minutesText(model.cost.firstJobSeconds / 60)}, this Mac’s median${model.cost.firstJobCount ? ` over ${model.cost.firstJobCount} switches` : ''}`
      : `${minutesText(model.cost.firstJobSeconds / 60)} default (${model.cost.firstJobCount ? 'under 3 switches to it here' : 'never run here'})`;
  return (
    <section
      className="rule-row"
      data-off={off || undefined}
      aria-labelledby={`${id}-name`}
    >
      <div className="rule-row-main">
        <div className="rule-row-name">
          <div className="rule-row-title">
            <i
              className="rule-swatch"
              style={{ background: modelColor(model.id) }}
              aria-hidden="true"
            />
            <strong id={`${id}-name`}>{name}</strong>
          </div>
          <div className="rule-row-toggle">
            <button
              type="button"
              role="switch"
              className="rule-switch"
              aria-checked={!off}
              aria-label={`Allow switching to ${name}`}
              disabled={disabled}
              onClick={() => change({ allowed: off })}
            >
              <span aria-hidden="true" />
            </button>
            <span className="rule-allowed">{off ? 'Off' : 'Allowed'}</span>
            {model.pressureNow != null && (
              // Load is a number, against usual as "× usual" (glossary, Andrew Oct 6): Fair /
              // Good / Great describe pay only (Model demand's pay zones, the same levels), never
              // load. The colour still matches the bar's pay zone at this load.
              <span
                className="pay-zone-chip"
                data-zone={zone ? (zone === 'low pay' ? 'quiet' : zone) : undefined}
              >
                Load {pressureText(model.pressureNow)}
                {model.usual != null && model.usual > 0
                  ? ` · ${timesUsual(model.pressureNow / model.usual)}`
                  : ''}
              </span>
            )}
          </div>
          {blocker && <small className="rule-row-why">{blocker}</small>}
          {state && <small className="rule-row-state">{state}</small>}
        </div>

        <div className="rule-row-controls">
          <div className="rule-bar">
            <ZoneBar
              zones={curveZones(curve, levels)}
              pressure={model.pressureNow}
              usual={model.usual}
              source={basisText(curve)}
              markers={marks}
            />
            <ZoneTicks />
            <p className="rule-bar-values">
              {markValues(model.pressureNow, model.usual, marks)}
            </p>
          </div>
          <div className="rule-row-inputs">
            <label className="rule-slider">
              <span>
                Switch at <strong className="rule-thr">{level(thr)}</strong>
              </span>
              <input
                type="range"
                min={0}
                max={STEPS.length - 1}
                step={1}
                value={ti}
                disabled={disabled || off}
                aria-label={`Switch point for ${name}`}
                aria-valuetext={`Load ${level(thr)}`}
                onChange={(e) =>
                  change({ switchAt: STEPS[Number(e.target.value)] })
                }
              />
            </label>
            <label className="rule-slider">
              <span>
                Back below <strong className="rule-back">{level(back)}</strong>
              </span>
              <input
                type="range"
                min={0}
                max={ti}
                step={1}
                value={Math.min(bi, ti)}
                disabled={disabled || off || ti === 0}
                aria-label={`Return point for ${name}`}
                aria-valuetext={`Load ${level(back)}`}
                onChange={(e) =>
                  change({ backBelow: STEPS[Number(e.target.value)] })
                }
              />
            </label>
            <div
              className="rule-holds"
              role="group"
              aria-label={`Hold for (${name})`}
            >
              <span>hold</span>
              {HOLDS.map((h) => (
                <button
                  key={h}
                  type="button"
                  aria-pressed={rule.holdMinutes === h}
                  disabled={disabled || off}
                  onClick={() => change({ holdMinutes: h })}
                >
                  {h}m
                </button>
              ))}
              <small>+5 min final check</small>
            </div>
          </div>
        </div>

        <dl className="rule-calc" aria-label={`${name}: calculator`}>
          <div>
            <dt>
              At Load {level(thr)} here{' '}
              <OtherFigureTag kind="curve" title={name} />
            </dt>
            <dd>
              <strong>{est != null ? perHour(est) : 'no data'}</strong>
              <span>
                {est == null
                  ? curve
                    ? `data up to ${level(curve.top)}`
                    : 'no pay figures yet'
                  : range
                    ? `likely ${perHour(range[0]).replace('¢/h', '')}–${perHour(range[1])}`
                    : 'estimate'}
              </span>
            </dd>
          </div>
          <div>
            <dt>vs {home}’s usual</dt>
            <dd>
              <strong
                data-tone={gain == null ? undefined : gain > 0 ? 'up' : 'down'}
              >
                {gain != null ? signedPerHour(gain) : '—'}
              </strong>
              <span>
                {pb != null
                  ? `stay ${minutesText(pb)}+ to pay back`
                  : gain != null
                    ? 'never pays back a switch'
                    : 'no figure to compare'}
              </span>
            </dd>
          </div>
          <div>
            <dt>Last week</dt>
            <dd>
              <strong
                data-tone={
                  sim && sim.trips ? (sim.net >= 0 ? 'up' : 'down') : undefined
                }
              >
                {sim && sim.trips ? signed(sim.net) : '—'}
              </strong>
              <span>
                {week === 'loading'
                  ? 'replaying…'
                  : week === 'missing' || !sim
                    ? 'no week to replay yet'
                    : sim.trips
                      ? `${sim.trips} switch${sim.trips === 1 ? '' : 'es'} · ${sim.awayHours.toFixed(1)} h`
                      : 'would not have switched'}
              </span>
            </dd>
          </div>
          <div>
            <dt>Switch cost, round trip</dt>
            <dd>
              <strong>{curve ? usd(c.total) : '—'}</strong>
              <span>pay from {basisText(curve)}</span>
            </dd>
          </div>
        </dl>
      </div>
      {curve && <p className="rule-share-note">{loadedNote([curve.share])}.</p>}
      {curve && (
        <details className="rule-cost">
          <summary>What the {usd(c.total)} switch cost is made of</summary>
          <dl>
            <dt>Going</dt>
            <dd>{usd(c.go)}</dd>
            <dd>
              {Math.round(c.goMinutes)} min before full pay: first paid job{' '}
              {firstJob}, plus the usual extra wait at Load{' '}
              {c.band === 'busy'
                ? `${level(costInputs.busyFrom)}+`
                : `under ${level(costInputs.busyFrom)}`}
              ,
              plus {Math.round(model.cost.rampMinutes)} min warm-up
            </dd>
            <dt>Coming back</dt>
            <dd>{usd(c.back)}</dd>
            <dd>
              {Math.round(c.backMinutes)} min of {home} pay: its first job (
              {minutesText(costInputs.homeFirstJobSeconds / 60)}{' '}
              {costInputs.homeFirstJobSource === 'own' ? 'here' : 'typical'}),
              the wait, and warm-up
            </dd>
            <dt>Base reward</dt>
            <dd>{usd(c.base)}</dd>
            <dd>
              {Number((2 * costInputs.epochsLost).toFixed(1))} periods lost, one
              per restart
            </dd>
            <dt>Failed load</dt>
            <dd>{usd(c.fail)}</dd>
            <dd>
              {Math.round(model.cost.failureChance * 100)}% chance it doesn’t
              load, then {Math.round(costInputs.darkMinutes)} min without work
            </dd>
          </dl>
          <p>
            {costInputs.switchCount != null
              ? `From this Mac’s ${costInputs.switchCount} switches${costInputs.since != null ? ` since ${shortDate(costInputs.since)}` : ''}, updated as it switches: a model’s own first-job time counts after 3 switches to it.`
              : 'BloomGauge’s defaults until this Mac has switched a few times.'}
          </p>
        </details>
      )}
      {warnings.map((w) => (
        <div key={w.code} className="rule-warning" role="note">
          <span>
            {w.text}
            {w.info && <InfoTip label="More about this warning">{w.info}</InfoTip>}
          </span>
          {w.fix && (
            <button
              type="button"
              disabled={locked}
              onClick={() => change(w.fix!.patch)}
            >
              {w.fix.label}
            </button>
          )}
        </div>
      ))}
    </section>
  );
});
