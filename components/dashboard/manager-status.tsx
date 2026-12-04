'use client';
import { approx } from '@/lib/approx';
import type { ReactNode } from 'react';
import {
  CircleAlert,
  CircleCheck,
  LoaderCircle,
  MapPin,
  ArrowUpRight,
  TrendingUp,
} from 'lucide-react';
import {
  armingText,
  duration,
  excursionProgress,
  followLine,
  followsRecommended,
  homeNoticeText,
  heldPick,
  homeSource,
  lastTripLine,
  centsRates,
  rate,
  ledgerText,
  recommendedLine,
  switchingLine,
  TRIAL_KIND,
  RULE_KIND,
  managerHeadline,
  glossaryText,
  managerSentence,
  withoutCircularHint,
  type ManagerView,
  type Readiness,
} from '@/lib/optimizer-manager';
import { num, shortModel } from './shared';
import { rememberModelNames } from '@/lib/model-label';
import { Button } from '@/components/ui/button';
import { InfoTip } from './info-tip';
import { SourceTag } from './source-tag';
import { ConfirmationProgress } from './optimizer-confirmation';
import type { OptimizerConfirmation } from '@/lib/optimizer-live';
import { ManagerWatchCard, RecommendedWeighedCard } from './manager-watch';
import { AdvisorCalls, AdvisorLine } from './advisor';
import { EXPLORE_KIND, exploreTrialLine } from '@/lib/manager-explore';

/** Catalog display names ("Qwen 3.8 27B") when known, else the name made from the id: the one
 * model name every screen uses (lib/model-label.ts). */
export type ModelNames = Record<string, string> | undefined;
export const labeler = (names: ModelNames) => {
  rememberModelNames(names);
  return shortModel;
};

const at = (value: number, now: number) => {
  const date = new Date(value * 1000);
  const today = date.toDateString() === new Date(now * 1000).toDateString();
  return date.toLocaleString([], {
    ...(today ? {} : { weekday: 'short' }),
    hour: 'numeric',
    minute: '2-digit',
  });
};

/** Current model and whether it is ready, with the concrete reason and since when. */
export function ReadinessLine({
  model,
  value,
  now,
  names,
  hideReason = false,
}: {
  model?: string | null;
  value: Readiness;
  now: number;
  names?: ModelNames;
  /** The reason is already the card's main sentence. */
  hideReason?: boolean;
}) {
  const label = labeler(names);
  return (
    <div className={`manager-readiness ${value.state}`}>
      <strong>{model ? label(model) : 'No model selected'}</strong>
      <small>
        {value.state === 'ready' ? (
          <CircleCheck size={14} aria-hidden="true" />
        ) : value.state === 'not-ready' ? (
          <CircleAlert size={14} aria-hidden="true" />
        ) : null}
        {value.label}
        {value.since != null && value.state === 'not-ready'
          ? ` since ${at(value.since, now)} (${duration(Math.max(0, now - value.since))})`
          : ''}
        {value.reason && value.state !== 'ready' && !hideReason
          ? ` · ${glossaryText(value.reason, label, [model, ...Object.keys(names ?? {})])}`
          : ''}
      </small>
    </div>
  );
}

/** What the manager is doing now and why, in the backend's own words. */
export function ManagerStatusCard({
  view,
  currentModel,
  readiness,
  now,
  names,
  busy = false,
  serving = true,
  trialAction,
  ruleAction,
  onOpenRules,
  onFollow,
  onReleasePin,
  confirmation = null,
}: {
  view: ManagerView;
  currentModel?: string | null;
  readiness: Readiness;
  now: number;
  names?: ModelNames;
  busy?: boolean;
  /** false: no "Serving now" row (the Models card's serving line already says it). */
  serving?: boolean;
  /** End trial / End trip, in the row of the trip they end (the headline above already names it,
   * so the card no longer repeats the trip in a banner). */
  trialAction?: ReactNode;
  ruleAction?: ReactNode;
  /** Opens Manager Switching Rules; absent (the owner's phone, older builds): the row has no link. */
  onOpenRules?: () => void;
  /** Let the Manager run Recommended (true) or today's home model (false); absent: no button. */
  onFollow?: (on: boolean) => void;
  /** "Run Recommended" while your pick holds: lets go of it. */
  onReleasePin?: () => void;
  /** The pay check before a move (demandAuto.confirmation): its progress bar, back from 1.64
   * (Andrew, Oct 29). */
  confirmation?: OptimizerConfirmation | null;
}) {
  const label = labeler(names);
  const headline = managerHeadline(view, currentModel, label, now);
  const ids = [currentModel, ...Object.keys(names ?? {})];
  const sentence = managerSentence(view, label, ids);
  const decision = glossaryText(withoutCircularHint(view.reason), label, [
    ...ids,
    view.home?.model,
    view.excursion?.target,
    view.excursion?.from,
    view.recovery?.failedTarget,
    view.recovery?.previous,
  ]);
  const homeModel = view.home?.model ?? null;
  // The first row says what the Manager runs: Recommended, or your pick (Andrew, Oct 29).
  const follows = followsRecommended(view);
  const held = heldPick(view);
  const following = !!view.following?.on;
  const runs = followLine(view, label);
  const switching = switchingLine(
    view.rules,
    homeModel,
    held,
    label,
    follows,
  );
  const recommended = follows
    ? null
    : recommendedLine(view.recommended, held, label, following);
  const away =
    view.excursion && (!currentModel || view.excursion.target === currentModel)
      ? view.excursion
      : null;
  // A trip your switch rule started has its own line; `excursion` is any other trip.
  const ruleTrip = away?.kind === RULE_KIND ? away : null;
  const excursion = ruleTrip ? null : away;
  const progress = away ? excursionProgress(away, now) : null;
  // What brings an evidence excursion home: in the "Why?" ⓘ, not on its row (copy cut, Oct 8).
  const returnRule =
    excursion && excursion.kind !== TRIAL_KIND && progress
      ? progress.spike
        ? 'It comes back early if demand collapses and no paid job arrives for 10 min; after 30 min, once the spike is over or no paid job arrives for 15 min.'
        : 'It comes back once the model it left pays as much again over the last hour, or sooner if pay drops.'
      : '';
  const recovery = view.recovery;
  const blocked = view.blocked.filter((b) => b.until > now);
  const Icon =
    headline.tone === 'good'
      ? CircleCheck
      : headline.tone === 'working'
        ? LoaderCircle
        : CircleAlert;
  return (
    <section
      className={`manager-status tone-${headline.tone}`}
      aria-label="What BloomGauge is doing"
      role="status"
      aria-live="polite"
    >
      {/* One line (BK Onboarding review, Oct 6): what the Manager is doing (why it runs that model
          is the Running row's, once: polish 1.62); the sentences behind "Why?" ⓘ. While dark,
          the watchdog speaks first; the decision's own reason (e.g. why home must wait) still
          matters, so both are in the tip. */}
      <div className="manager-status-head">
        <Icon
          size={18}
          aria-hidden="true"
          className={headline.tone === 'working' ? 'spin' : undefined}
        />
        <strong>
          {headline.title}
          {(sentence || decision || returnRule) && (
            <InfoTip label="Why?">
              {sentence}
              {decision && decision !== sentence ? ` ${decision}` : ''}
              {returnRule ? ` ${returnRule}` : ''}
            </InfoTip>
          )}
        </strong>
      </div>
      {/* While the Manager is moving, the pay check it waits on, with its timer (Andrew, Oct 29). */}
      {view.action === 'move' && confirmation && (
        <ConfirmationProgress value={confirmation} now={now} />
      )}
      {/* The advisor (Andrew, Oct 30): the call in one line with its chance; tap for evidence.
          Only while your pick holds: following Recommended, the Running row already names the
          next move and when, and during a trip the trip is the one status (Oct 30: the card
          showed a trial, the advisor's switch and the Running row's move at once). */}
      {!follows && !away && (
        <>
          <AdvisorLine advice={view.recommended?.advice ?? null} label={label} />
          <AdvisorCalls calls={view.recommended?.calls ?? []} now={now} label={label} />
        </>
      )}
      <dl className="manager-facts">
        {runs ? (
          <div>
            <dt>
              <TrendingUp size={13} aria-hidden="true" />
              Running
            </dt>
            <dd>
              <strong>
                Recommended · {runs.title}
                {runs.step && (
                  <>
                    {' '}
                    <SourceTag source={runs.step} title={runs.title} />
                  </>
                )}
              </strong>
              <small>{runs.detail}</small>
              {runs.next && <small>{runs.next}</small>}
              {!away && (
                <RecommendedWeighedCard
                  recommended={view.recommended ?? null}
                  following={view.following ?? null}
                  label={label}
                />
              )}
            </dd>
          </div>
        ) : (
          <div>
            <dt>
              {held && <MapPin size={13} aria-hidden="true" />}
              Running
            </dt>
            <dd>
              <strong>
                {homeModel
                  ? `${held ? 'Your pick · ' : ''}${label(homeModel)}`
                  : 'Not chosen yet'}
              </strong>
              <small>{homeSource(view.home, view.pinned)}</small>
              {view.home?.failedAt != null && (
                <small className="warning-text">
                  Could not be restored at {at(view.home.failedAt, now)}. Pick
                  it again to retry.
                </small>
              )}
            </dd>
          </div>
        )}
        {recommended && (
          <div>
            <dt>Recommended</dt>
            <dd>
              <strong>
                {recommended.title}
                {recommended.step && (
                  <>
                    {' '}
                    <SourceTag
                      source={recommended.step}
                      title={recommended.title}
                    />
                  </>
                )}
              </strong>
              <small>{recommended.detail}</small>
              {following && held && onReleasePin ? (
                <Button
                  variant="outline"
                  className="manager-switching-link"
                  disabled={busy}
                  onClick={onReleasePin}
                >
                  Run Recommended
                </Button>
              ) : (
                !following &&
                !view.pinned &&
                onFollow && (
                  <Button
                    variant="outline"
                    className="manager-switching-link"
                    disabled={busy}
                    onClick={() => onFollow(true)}
                  >
                    Let the Manager run it
                  </Button>
                )
              )}
            </dd>
          </div>
        )}
        {switching && (
          <div>
            <dt>Switching</dt>
            <dd className="manager-switching">
              <strong>
                {switching.title}
                <InfoTip label="Why?">{switching.detail}</InfoTip>
              </strong>
              {switching.action && onOpenRules && (
                <Button variant="link" onClick={onOpenRules}>
                  {switching.action}
                </Button>
              )}
            </dd>
          </div>
        )}
        {serving && (
          <div>
            <dt>Serving now</dt>
            <dd>
              <ReadinessLine
                model={currentModel}
                value={readiness}
                now={now}
                names={names}
                hideReason={
                  !!readiness.reason &&
                  sentence.replace(/\.$/, '').includes(readiness.reason)
                }
              />
            </dd>
          </div>
        )}
        {excursion && excursion.kind === TRIAL_KIND && (
          <div>
            <dt>
              <ArrowUpRight size={13} aria-hidden="true" />
              Your trial
            </dt>
            <dd>
              <strong>
                {label(excursion.target)}
                {excursion.from ? ` · away from ${label(excursion.from)}` : ''}
              </strong>
              <small>
                {progress?.elapsed != null
                  ? `${duration(progress.elapsed)} so far · `
                  : ''}
                {excursion.until != null
                  ? `ends at ${at(excursion.until, now)}`
                  : 'until you end it'}
              </small>
              <small>
                {excursion.realizedUsdPerHour != null
                  ? `Paying ${rate(excursion.realizedUsdPerHour)} so far`
                  : 'Pay shows about 10 min in'}
                {excursion.homeUsdPerHour != null
                  ? ` · the model it left ${approx(rate(excursion.homeUsdPerHour))}`
                  : ''}
              </small>
              {trialAction}
            </dd>
          </div>
        )}
        {ruleTrip && (
          <div>
            <dt>
              <ArrowUpRight size={13} aria-hidden="true" />
              Switch rule
            </dt>
            <dd>
              <strong>
                {label(ruleTrip.target)}
                {ruleTrip.from ? ` · away from ${label(ruleTrip.from)}` : ''}
              </strong>
              {ruleTrip.rule && (
                <small>
                  {ruleTrip.rule.switchAt != null
                    ? `Switched at Load ${num(ruleTrip.rule.switchAt, 2)}`
                    : 'Switched on your rule'}
                  {ruleTrip.rule.backBelow != null
                    ? ` · back below ${num(ruleTrip.rule.backBelow, 2)}`
                    : ''}
                </small>
              )}
              <small>
                {progress?.elapsed != null
                  ? `${duration(progress.elapsed)} so far · `
                  : ''}
                {ruleTrip.realizedUsdPerHour != null
                  ? `paying ${rate(ruleTrip.realizedUsdPerHour)}`
                  : 'pay shows about 10 min in'}
              </small>
              {ruleAction}
            </dd>
          </div>
        )}
        {excursion && excursion.kind !== TRIAL_KIND && progress && (
          <div>
            <dt>
              <ArrowUpRight size={13} aria-hidden="true" />
              {excursion.kind === EXPLORE_KIND ? 'Trying a new model' : 'Trip'}
            </dt>
            <dd>
              <strong>
                {label(excursion.target)}
                {excursion.from ? ` · away from ${label(excursion.from)}` : ''}
              </strong>
              {excursion.reason && (
                <small>
                  {centsRates(withoutCircularHint(excursion.reason))}
                </small>
              )}
              <small>
                {progress.spike
                  ? `Demand spike · ${excursion.from ? label(excursion.from) : 'the model it left'} pays ${approx(rate(progress.predicted))}`
                  : `Predicted ${rate(progress.predicted)}`}
                {progress.realized != null
                  ? ` · so far ${rate(progress.realized)}`
                  : ''}
              </small>
              {excursion.kind === EXPLORE_KIND && excursion.startedAt != null && (
                <small>
                  {exploreTrialLine(
                    {
                      model: excursion.target,
                      from: excursion.from ?? null,
                      startedAt: excursion.startedAt,
                      firstJobBy: excursion.startedAt + 20 * 60,
                      judgeAt: excursion.startedAt + 65 * 60,
                      predictedUsdPerHour: null,
                      fromUsdPerHour: null,
                    },
                    (s) => at(s, now),
                  )}
                </small>
              )}
              {/* What brings it back is in the "Why?" ⓘ (returnRule); the row keeps the latest time. */}
              {progress.elapsed != null && (
                <small>
                  {duration(progress.elapsed)} so far · back by{' '}
                  {at((excursion.startedAt ?? now) + progress.maxSeconds, now)}{' '}
                  at the latest
                </small>
              )}
            </dd>
          </div>
        )}
        {recovery && (
          <div>
            <dt>Recovery</dt>
            <dd>
              <strong>
                {recovery.failedTarget
                  ? `${label(recovery.failedTarget)} did not become ready`
                  : 'A switch did not finish'}
                {recovery.at != null ? ` at ${at(recovery.at, now)}` : ''}
              </strong>
              <small>
                {recovery.previous
                  ? `Restoring ${label(recovery.previous)}`
                  : 'Restoring the last working model'}
                {recovery.attempts
                  ? ` · ${recovery.attempts} of 2 restores tried`
                  : ''}
                {recovery.interrupted ? ' · the app closed mid-switch' : ''}
              </small>
            </dd>
          </div>
        )}
        {view.watchdog?.nextAt != null && view.watchdog.nextAt > now && (
          <div>
            <dt>Next restore</dt>
            <dd>
              <strong>{at(view.watchdog.nextAt, now)}</strong>
              <small>
                {view.watchdog.attempts
                  ? `${view.watchdog.attempts} restore${view.watchdog.attempts === 1 ? '' : 's'} tried so far`
                  : 'Readiness watchdog'}
              </small>
            </dd>
          </div>
        )}
        {view.retryAt != null && view.retryAt > now && (
          <div>
            <dt>Retry</dt>
            <dd>
              <strong>{at(view.retryAt, now)}</strong>
              <small>The last move didn’t start; nothing changed.</small>
            </dd>
          </div>
        )}
        {view.arming && (
          <div>
            <dt>Watching</dt>
            <dd>
              <small>
                {armingText(view.arming, view.evidence?.rows, label, now)}
              </small>
            </dd>
          </div>
        )}
        {!!blocked.length && (
          <div>
            <dt>Held back</dt>
            <dd>
              {blocked.map((b) => (
                <small key={b.model}>
                  {label(b.model)} until {at(b.until, now)} · failed to load
                </small>
              ))}
            </dd>
          </div>
        )}
        {view.ledger && (
          <div>
            <dt>Switch record</dt>
            <dd>
              <small>
                {ledgerText(view.ledger, homeModel, label, view.pinned)}
              </small>
            </dd>
          </div>
        )}
        {!away && view.lastExcursion?.endedAt != null && (
          <div>
            <dt>
              {view.lastExcursion.kind === TRIAL_KIND
                ? 'Last trial'
                : view.lastExcursion.kind === RULE_KIND
                  ? 'Last rule trip'
                  : 'Last trip'}
            </dt>
            <dd>
              <small>{lastTripLine(view.lastExcursion, label)}</small>
            </dd>
          </div>
        )}
      </dl>
    </section>
  );
}
