'use client';
// "Why not earning?" and the Reliability card (Guardian G8, private). Pure logic and copy live
// in lib/guardian-why.ts, including what a poll brings (feedUpdate), whether the view is live,
// paused or can't reach the Mac (feedView), and the "Try it" confirmation (tryStep); data comes
// from /api/guardian/health (G3), /api/guardian/report (native/guardian_report.py, with G1's
// and G2's settings in brief), /api/guardian/updates (G9) and /api/guardian/fit (G10). Any of
// them may be missing (404 in a build without it): the views say what they can and never show
// a wrong answer. The one action opens the screen or card for the fix, or (G10's "Try it")
// sends the model controls' own manual switch after a confirmation that says what the pick
// changes; nothing here changes a setting by itself.
import { useEffect, useMemo, useState } from 'react';
import {
  ArrowRight,
  Circle,
  CircleCheck,
  CirclePause,
  CircleQuestionMark,
  CircleX,
  TriangleAlert,
} from 'lucide-react';
import { startChartPolling } from '@/lib/chart-polling';
import { sharedGet } from '@/lib/shared-get';
import { usePageVisible } from '@/lib/use-page-visibility';
import { useOverviewCard } from '@/lib/overview-cards';
import {
  manualRequestKey,
  trialLabel,
  validManualControl,
  type ManualRequest,
} from '@/lib/manual-control';
import { readServingNow } from '@/lib/serving-now';
import {
  SCREEN_BUTTONS,
  TARGETS,
  actionButton,
  durationText,
  earningChain,
  emptyFeed,
  feedFailed,
  feedNotice,
  feedUpdate,
  feedView,
  notSetUpChain,
  overviewCallout,
  reliabilityCard,
  restartAnswer,
  restartConfirmation,
  tryStep,
  yourMove,
  type Feed,
  type FeedReply,
  type FeedSource,
  type FeedView,
  type Fmt,
  type LinkState,
  type TryStep,
  type UserAction,
} from '@/lib/guardian-why';
import { useAppNavigation, useScreenActive } from './app-navigation';
import { SetupStepsLink } from './darkbloom-setup';
import { DarkbloomSignIn } from './darkbloom-signin';
import { InfoTip } from './info-tip';
import { TestMyMac } from './nudge-key';
import { finishFeatureTask, WHY_READ_MS } from '@/lib/feature-counts';
import { shortModel } from './shared';
import './guardian-why.css';

const SOURCES: Record<FeedSource, string> = {
  health: '/api/guardian/health',
  report: '/api/guardian/report',
  updates: '/api/guardian/updates',
  fit: '/api/guardian/fit',
};
const CORE: FeedSource[] = ['health', 'report'];
const ALL: FeedSource[] = ['health', 'report', 'updates', 'fit'];
const SHARED_MS = 20000; // the Overview and the screen share one request

async function readOptional(response: Response): Promise<FeedReply> {
  if (response.status === 404) return { missing: true, value: null };
  if (!response.ok)
    throw new Error(
      `Unavailable (HTTP ${response.status}). Retrying automatically.`,
    );
  try {
    return { missing: false, value: await response.json() };
  } catch {
    throw new Error('Unreadable reply. Retrying automatically.');
  }
}

/** The sources this view needs, polled while it is visible and not paused. A source that
 * fails keeps its last reply; one that 404s is absent from this build (lib feedUpdate). */
function useFeed(paused: boolean, intervalMs: number, sources = CORE): Feed {
  const active = useScreenActive();
  const visible = usePageVisible();
  const [feed, setFeed] = useState<Feed>(emptyFeed);
  const key = sources.join(',');
  useEffect(() => {
    if (!active || !visible || paused) return;
    const wanted = key.split(',') as FeedSource[];
    return startChartPolling({
      issueContext: 'overview',
      intervalMs,
      load: async (signal) =>
        // Never throws: these sources are optional, and the dashboard's own connection status
        // (and support prompts) belong to the snapshot poll, not to them.
        Promise.all(
          wanted.map((source) =>
            (
              sharedGet(
                SOURCES[source],
                SHARED_MS,
                signal,
                readOptional,
              ) as Promise<FeedReply>
            ).catch((error: unknown) =>
              error instanceof Error ? error : new Error('Unavailable.'),
            ),
          ),
        ),
      onValue: (replies) =>
        setFeed((previous) =>
          feedUpdate(
            previous,
            Object.fromEntries(wanted.map((s, i) => [s, replies[i]])),
            Date.now() / 1000,
          ),
        ),
      onError: () => setFeed((previous) => feedFailed(previous, wanted)),
    });
  }, [active, visible, paused, intervalMs, key]);
  return feed;
}

/** This device's clock, and when the top-bar pause began (null while live): the views freeze
 * there, as the rest of the page freezes at its last snapshot (app/page.tsx). */
function useClock(paused: boolean) {
  const [now, setNow] = useState(() => Date.now() / 1000);
  const [pausedAt, setPausedAt] = useState<number | null>(null);
  useEffect(() => {
    const at = Date.now() / 1000;
    setNow(at);
    setPausedAt(paused ? at : null);
    if (paused) return;
    const timer = setInterval(() => setNow(Date.now() / 1000), 30000);
    return () => clearInterval(timer);
  }, [paused]);
  return { clock: now, pausedAt: paused ? (pausedAt ?? now) : null };
}

/** The feed as the views draw it (lib feedView), at the Mac's time. */
function useView(paused: boolean, intervalMs: number, sources = CORE) {
  const feed = useFeed(paused, intervalMs, sources);
  const { clock, pausedAt } = useClock(paused);
  return feedView(feed, clock, pausedAt, sources);
}

function formatter(now: number): Fmt {
  const today = new Date(now * 1000).toDateString();
  return {
    now,
    clock: (at) => {
      const date = new Date(at * 1000);
      return date.toDateString() === today
        ? date.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' })
        : date.toLocaleString([], {
            weekday: 'short',
            hour: 'numeric',
            minute: '2-digit',
          });
    },
    model: shortModel,
  };
}

// ---- Overview: the status line when Darkbloom's verdict isn't "earning" ------------------

/** Under Overview's summary line: shown only while Darkbloom says this Mac isn't earning, and
 * never as an alarm for deliberate quiet (a stop is a neutral line; sleep and Darkbloom
 * updating itself show nothing). Frozen with the page while paused; hidden while the reading
 * isn't current. */
export function GuardianCallout({
  paused = false,
  serving = null,
}: {
  paused?: boolean;
  /** The snapshot's provider.servingNow: a request in flight now (lib/serving-now). */
  serving?: unknown;
}) {
  const { navigate } = useAppNavigation();
  const view = useView(paused, 60000);
  const callout = overviewCallout(
    view.state === 'live' || view.state === 'paused' ? view.input.health : null,
    formatter(view.now),
    readServingNow(serving),
  );
  useOverviewCard('guardian-callout', !!callout);
  if (!callout) return null;
  return (
    <div
      className="guardian-callout"
      data-tone={callout.tone}
      // <output> holds phrasing content only; this live region holds a block and a button.
      // oxlint-disable-next-line jsx-a11y/prefer-tag-over-role
      role="status"
    >
      <div>
        <strong>{callout.title}</strong>
        <small>{callout.detail}</small>
      </div>
      <button type="button" onClick={() => navigate('why')}>
        See why <ArrowRight size={15} aria-hidden="true" />
      </button>
    </div>
  );
}

// ---- The Reliability card ------------------------------------------------------------------

/** Compact report card: earning-ready share, Macs like this one, dark time by cause,
 * restarts by who, typical time to recover and time since the last problem. */
export function GuardianReliability({ paused = false }: { paused?: boolean }) {
  const view = useView(paused, 60000);
  return <ReliabilityCard view={view} details />;
}

function ReliabilityCard({
  view,
  details,
}: {
  view: FeedView;
  /** Link to Why not earning? (not on that screen itself). */
  details: boolean;
}) {
  const { navigate } = useAppNavigation();
  const { health, report, healthGap } = view.input;
  const card = useMemo(
    () => reliabilityCard(health, report, formatter(view.now), healthGap),
    [health, report, healthGap, view.now],
  );
  if (view.state === 'loading' || view.state === 'absent' || !card.available)
    return null;
  const last = card.lastIncident;
  return (
    <section
      className="panel guardian-card"
      id={details ? 'overview-reliability' : undefined}
      aria-labelledby="guardian-card-title"
    >
      {/* Pass 2: a kit card, a plain title with no eyebrow or slogan. */}
      <div className="panel-heading">
        <h2 id="guardian-card-title" className="std-card-title">
          Reliability
        </h2>
        {details && (
          <button
            type="button"
            className="text-link"
            onClick={() => navigate('why')}
          >
            Why not earning? <ArrowRight size={15} aria-hidden="true" />
          </button>
        )}
      </div>
      <dl className="guardian-stats std-stats">
        <div>
          <dt>Ready · 24 h</dt>
          <dd>{card.ready24h}</dd>
        </div>
        <div>
          <dt>Ready · 7 d</dt>
          <dd>{card.ready7d}</dd>
        </div>
        <div data-ongoing={last?.ongoing || undefined}>
          <dt>Last problem</dt>
          <dd>{last ? last.value : '—'}</dd>
          {last?.detail && <small>{last.detail}</small>}
        </div>
      </dl>
      {card.readyNote && <p className="guardian-muted">{card.readyNote}</p>}
      {card.peers && (
        <div className="guardian-peers">
          <p>
            <strong>Model loaded while online</strong>
            <span>
              {card.peers.window} · {card.peers.cell} · {card.peers.macs} Macs
            </span>
          </p>
          <div className="guardian-bars">
            {card.peers.self && (
              <PeerBar label="This Mac" value={card.peers.self} tone="self" />
            )}
            <PeerBar
              label="Macs like yours"
              value={card.peers.peers}
              tone="peers"
            />
          </div>
        </div>
      )}
      {/* Pass 3: the week's not-ready time as one line, not a bar of the causes' mix (that
          drew a 9-minute blip full width, as if not ready all week). */}
      {card.darkLine && <p className="guardian-dark-line">{card.darkLine}</p>}
      <dl className="guardian-stats guardian-stats-two std-stats">
        <div>
          <dt>Restarts · 7 d</dt>
          <dd>{card.restarts ? card.restarts.total : '—'}</dd>
          {card.restarts && card.restarts.parts.length > 0 && (
            <small>
              {card.restarts.parts
                .map((p) => `${p.label} ${p.count}`)
                .join(' · ')}
            </small>
          )}
        </div>
        <div>
          <dt>Time to recover</dt>
          <dd>{card.recover ? durationText(card.recover.minutes) : '—'}</dd>
          {card.recover && (
            <small>
              typical, over {card.recover.runs}{' '}
              {card.recover.runs === 1 ? 'problem' : 'problems'}
            </small>
          )}
        </div>
      </dl>
      <p className="guardian-muted">
        {card.readyLine}
        <InfoTip label="What ready means">{card.readyMeaning}</InfoTip>
      </p>
    </section>
  );
}

function PeerBar({
  label,
  value,
  tone,
}: {
  label: string;
  value: string;
  tone: 'self' | 'peers';
}) {
  const width = Number.parseFloat(value);
  return (
    <div className="guardian-bar" data-tone={tone}>
      <span>{label}</span>
      <div aria-hidden="true">
        <i
          style={{
            width: `${Number.isFinite(width) ? Math.min(100, width) : 0}%`,
          }}
        />
      </div>
      <strong>{value}</strong>
    </div>
  );
}

// ---- Why not earning? ------------------------------------------------------------------------

const ICONS: Record<LinkState, typeof CircleCheck> = {
  ok: CircleCheck,
  warn: TriangleAlert,
  broken: CircleX,
  unknown: CircleQuestionMark,
  paused: CirclePause,
  todo: Circle,
};
const STATE_WORDS: Record<LinkState, string> = {
  ok: 'holds',
  warn: 'at risk',
  broken: 'broken',
  unknown: 'not known',
  paused: 'paused',
  todo: 'not yet',
};

/** More → "Why not earning?": the earning chain link by link, with measured values, what
 * BloomGauge did, when things are checked next, and the one fix that is the user's. Paused,
 * it freezes at the pause; when BloomGauge on the Mac can't be reached, it keeps the last
 * reading, as of its time. */
export function GuardianWhy({
  paused = false,
  serving = null,
  settingUp = false,
}: {
  paused?: boolean;
  /** The snapshot's provider.servingNow: a request in flight now (lib/serving-now). */
  serving?: unknown;
  /** Darkbloom isn't set up yet: Overview shows its setup card (app/page.tsx settingUp). */
  settingUp?: boolean;
}) {
  const view = useView(paused, 30000, ALL);
  const fmt = formatter(view.now);
  const read = earningChain(
    {
      ...view.input,
      serving: view.state === 'live' ? readServingNow(serving) : null,
    },
    fmt,
  );
  // Pass 3: while Darkbloom isn't set up, the home's answer and neutral steps, not a fault.
  const chain = settingUp ? notSetUpChain(read) : read;
  const move = yourMove(chain);
  const { notice, asOf, footer } = feedNotice(view, fmt);
  const show =
    view.state !== 'loading' &&
    view.state !== 'absent' &&
    (view.data || view.state === 'live');
  // Anonymous feature counts: the explanation on screen for 5 seconds is "read" (the task
  // started when this screen opened, lib/feature-counts.ts countScreen).
  const screenActive = useScreenActive();
  const explained = !!show && screenActive;
  useEffect(() => {
    if (!explained) return;
    const timer = setTimeout(
      () => finishFeatureTask('why_not_earning'),
      WHY_READ_MS,
    );
    return () => clearTimeout(timer);
  }, [explained]);
  return (
    <>
      <section
        className="panel guardian-why"
        aria-labelledby="guardian-why-title"
      >
        {/* Pass 2 (spec §4 More): a plain title, no eyebrow. */}
        <div className="panel-heading">
          <h2 id="guardian-why-title" className="std-card-title">
            Why not earning?
          </h2>
          {/* No link to the Reliability card (pass 3, spec §4): it is right below. */}
        </div>
        {notice && (
          <output className="guardian-feed" data-state={view.state}>
            {notice}
          </output>
        )}
        {show && (
          <>
            {asOf && <p className="guardian-as-of">{asOf}</p>}
            <div
              className="guardian-verdict"
              data-tone={chain.tone}
              // <output> holds phrasing content only; this live region holds a paragraph.
              // oxlint-disable-next-line jsx-a11y/prefer-tag-over-role
              role="status"
            >
              <strong>{chain.headline}</strong>
              {settingUp && <SetupStepsLink />}
              {(chain.summary || chain.more) && (
                <p>
                  {chain.summary}
                  {chain.more && (
                    <InfoTip label="More about this">{chain.more}</InfoTip>
                  )}
                </p>
              )}
            </div>
            {/* A missing or expired Darkbloom login: the same Sign in to Darkbloom as the
                Earnings notice (Mac only; nothing otherwise). */}
            {!settingUp && <DarkbloomSignIn source="why" />}
            {chain.action?.run?.kind === 'restart' ? (
              <RestartBox
                key={chain.action.label}
                action={chain.action}
                fmt={fmt}
                live={view.state === 'live'}
              />
            ) : (
              chain.action && (
                <ActionBox
                  key={chain.action.label}
                  action={chain.action}
                  fmt={fmt}
                  manager={view.input.report?.bloomgauge?.manager ?? null}
                  live={view.state === 'live'}
                />
              )
            )}
            {/* Test my Mac (beta 55): the nudge key's one test request, from here too. Mac
                only: on the phone the route answers Mac only and nothing shows. In a quiet
                spell with no fix it is the "Your move" (pass 3); not before setup. */}
            {move ? (
              <div className="guardian-move">
                <p>
                  <b>Your move:</b> {move}
                </p>
                <TestMyMac />
              </div>
            ) : (
              !settingUp && <TestMyMac />
            )}
            <ol className="guardian-chain">
              {chain.links.map((link, index) => {
                const Icon = ICONS[link.state];
                return (
                  <li
                    key={link.id}
                    className="guardian-link"
                    data-state={link.state}
                  >
                    <Icon
                      className="guardian-link-icon"
                      size={20}
                      aria-hidden="true"
                    />
                    <div>
                      <p className="guardian-link-head">
                        <strong>
                          {index + 1}. {link.label}
                        </strong>
                        <span className="sr-only">
                          {' '}
                          ({STATE_WORDS[link.state]})
                        </span>
                      </p>
                      <p className="guardian-link-value">{link.value}</p>
                      {link.note && (
                        <p className="guardian-link-note">
                          {link.note}
                          {link.more && (
                            <InfoTip label={`More about ${link.label}`}>
                              {link.more}
                            </InfoTip>
                          )}
                        </p>
                      )}
                      {link.says && (
                        <p className="guardian-link-did">
                          <b>Darkbloom says:</b> {link.says}
                        </p>
                      )}
                      {link.did && (
                        <p className="guardian-link-did">
                          <b>BloomGauge:</b> {link.did}
                        </p>
                      )}
                      {link.next && (
                        <p className="guardian-link-did">
                          <b>Next:</b> {link.next}
                        </p>
                      )}
                      {link.warnings.map((w) => (
                        <div
                          key={w.title}
                          className="guardian-warning"
                          data-level={w.level}
                        >
                          <strong>{w.title}</strong>
                          {w.text && <span>{w.text}</span>}
                          {w.fix && (
                            <span>
                              <b>What to do:</b> {w.fix}
                            </span>
                          )}
                        </div>
                      ))}
                    </div>
                  </li>
                );
              })}
            </ol>
            {chain.bloomgauge && (
              <p className="guardian-now">
                <b>BloomGauge now:</b> {chain.bloomgauge}
              </p>
            )}
            {chain.recent.length > 0 && (
              <details className="guardian-recent">
                <summary>What BloomGauge did lately</summary>
                <ul>
                  {chain.recent.map((a, i) => (
                    <li
                      key={`${i}-${a.at}`}
                      data-refused={a.ok === false || undefined}
                    >
                      <time dateTime={new Date(a.at * 1000).toISOString()}>
                        {fmt.clock(a.at)}
                      </time>
                      <span>
                        {a.who === 'you'
                          ? 'You: '
                          : a.who === 'darkbloom'
                            ? 'Darkbloom: '
                            : ''}
                        {a.text}
                      </span>
                    </li>
                  ))}
                </ul>
              </details>
            )}
            {footer && <output className="guardian-muted">{footer}</output>}
          </>
        )}
      </section>
      {/* Nothing is measured before Darkbloom is set up (the home shows no card either). */}
      {!settingUp && <ReliabilityCard view={view} details={false} />}
    </>
  );
}

/** Opens a card on another screen: its screen first, then the card scrolled into view once
 * that screen shows it (it may still be loading), as the Guide jumps to its sections. A card
 * that folds (Keep my model loaded) opens. Cards above it can still be loading and push it
 * down (Overview's charts fetch once Overview shows), so for a few seconds it is brought back
 * into view if that happens, until the person scrolls or types. */
function reveal(id: string) {
  let tries = 0;
  let touched = false;
  const inputs = ['wheel', 'touchstart', 'keydown', 'pointerdown'] as const;
  const touch = () => {
    touched = true;
  };
  for (const name of inputs) window.addEventListener(name, touch, { passive: true });
  const done = () => {
    for (const name of inputs) window.removeEventListener(name, touch);
  };
  const follow = (element: Element, checks: number) => {
    if (touched || checks >= 12) return done();
    const top = element.getBoundingClientRect().top;
    if (top > window.innerHeight / 2) element.scrollIntoView({ block: 'start' });
    setTimeout(() => follow(element, checks + 1), 250);
  };
  const step = () => {
    const element = document.getElementById(id);
    if (element && element.offsetParent !== null) {
      if (element instanceof HTMLDetailsElement) element.open = true;
      element.scrollIntoView({ block: 'start', behavior: 'smooth' });
      setTimeout(() => follow(element, 0), 600);
    } else if (++tries < 40) setTimeout(step, 100);
    else done();
  };
  setTimeout(step, 50);
}

type Try =
  | { step: 'idle' }
  | { step: 'checking' }
  | { step: 'sending' }
  | TryStep;

/** The one fix that is the user's: open the screen (or card) for it, or (G10's "Try it")
 * switch model from here through the model controls' own manual switch, after a confirmation
 * that says what the pick changes (lib tryStep). Only on a live view: a frozen or old reading
 * never sends a switch. */
function ActionBox({
  action,
  fmt,
  manager,
  live,
}: {
  action: UserAction;
  fmt: Fmt;
  /** The report's reading of the Manager (null: unknown). */
  manager: boolean | null;
  live: boolean;
}) {
  const { navigate } = useAppNavigation();
  const [attempt, setAttempt] = useState<Try>({ step: 'idle' });
  const run = action.run;
  async function check() {
    if (!run) return;
    setAttempt({ step: 'checking' });
    let state: unknown = null;
    try {
      const response = await fetch('/api/model-control', {
        cache: 'no-store',
        signal: AbortSignal.timeout(10000),
      });
      state = response.ok ? await response.json() : null;
    } catch {
      state = null; // said as "Model status isn't available right now."
    }
    setAttempt(
      tryStep(
        state,
        run.model,
        fmt.model(run.model),
        crypto.randomUUID(),
        Date.now() / 1000,
        manager,
        run.trialHours !== undefined
          ? {
              hours: run.trialHours,
              // Where the trial goes back: the model running now (manager.manual_queued).
              back:
                validManualControl(state) && state.currentModel
                  ? fmt.model(state.currentModel)
                  : 'the model running now',
            }
          : undefined,
      ),
    );
  }
  function remember(request: ManualRequest | null) {
    // The model controls pick the request up from here and follow it (manual-model.tsx).
    try {
      if (request)
        localStorage.setItem(manualRequestKey, JSON.stringify(request));
      else localStorage.removeItem(manualRequestKey);
    } catch {
      /* The server's receipts still reconcile the model controls. */
    }
    window.dispatchEvent(new Event('bloom-manual-request'));
  }
  async function send(request: ManualRequest) {
    setAttempt({ step: 'sending' });
    remember(request);
    try {
      const response = await fetch('/api/model-control', {
        method: 'POST',
        signal: AbortSignal.timeout(15000),
        headers: {
          'Content-Type': 'application/json',
          'X-Bloom-Action': 'manual-model',
        },
        body: JSON.stringify(request),
      });
      const value: unknown = await response.json().catch(() => null);
      if (!response.ok) {
        if (response.status >= 400 && response.status < 500) remember(null);
        throw new Error(
          value &&
            typeof value === 'object' &&
            'error' in value &&
            typeof value.error === 'string'
            ? value.error
            : 'Switch failed. Check Model controls.',
        );
      }
      navigate('now#controls'); // the model controls show the switch as it happens
    } catch (error) {
      setAttempt({
        step: 'blocked',
        text:
          error instanceof Error &&
          !['AbortError', 'TimeoutError'].includes(error.name)
            ? error.message
            : 'Reply interrupted. Check Model controls.',
      });
    }
  }
  function open() {
    if (!action.screen) return;
    navigate(action.screen);
    if (action.target) reveal(TARGETS[action.target]);
  }
  const button = actionButton(action);
  return (
    <div className="guardian-action">
      <div>
        <strong>Your move: {action.label}</strong>
        <span>
          {attempt.step === 'confirm' || attempt.step === 'blocked'
            ? attempt.text
            : action.detail}
        </span>
      </div>
      {run ? (
        attempt.step === 'confirm' ? (
          <div className="guardian-action-buttons">
            <button
              type="button"
              disabled={!live}
              onClick={() => send(attempt.request)}
            >
              {attempt.button}
            </button>
            <button type="button" onClick={() => setAttempt({ step: 'idle' })}>
              Cancel
            </button>
          </div>
        ) : attempt.step === 'blocked' ? (
          <button type="button" onClick={() => navigate('now#controls')}>
            {SCREEN_BUTTONS['now#controls']}{' '}
            <ArrowRight size={15} aria-hidden="true" />
          </button>
        ) : (
          <button
            type="button"
            disabled={attempt.step !== 'idle' || !live}
            onClick={() => void check()}
          >
            {attempt.step !== 'idle'
              ? 'Checking…'
              : run.trialHours !== undefined
                ? `Try for ${trialLabel(run.trialHours)}`
                : 'Try it'}
          </button>
        )
      ) : (
        button && (
          <button type="button" onClick={open}>
            {button} <ArrowRight size={15} aria-hidden="true" />
          </button>
        )
      )}
    </div>
  );
}

type Restart =
  | { step: 'idle' | 'confirm' | 'sending' }
  | { step: 'done' | 'blocked'; text: string };

/** "Restart Darkbloom" (base reward only): confirmed first, then handed to the stall ladder,
 * which restarts through its own path and the restart budget; a refusal says why (lib
 * restartAnswer). Only on a live view. */
function RestartBox({
  action,
  fmt,
  live,
}: {
  action: UserAction;
  fmt: Fmt;
  live: boolean;
}) {
  const { navigate } = useAppNavigation();
  const [attempt, setAttempt] = useState<Restart>({ step: 'idle' });
  const model = action.run!.model;
  async function send() {
    setAttempt({ step: 'sending' });
    let value: unknown = null;
    try {
      const response = await fetch('/api/optimizer/control', {
        method: 'POST',
        signal: AbortSignal.timeout(15000),
        headers: {
          'Content-Type': 'application/json',
          'X-Bloom-Action': 'optimizer',
        },
        body: JSON.stringify({
          action: 'restart-darkbloom',
          requestId: crypto.randomUUID(),
          model,
        }),
      });
      value = await response.json().catch(() => null);
    } catch {
      value = null; // said as "The restart wasn't accepted."
    }
    const answer = restartAnswer(value);
    setAttempt({ step: answer.ok ? 'done' : 'blocked', text: answer.text });
  }
  return (
    <div className="guardian-action">
      <div>
        <strong>Your move: {action.label}</strong>
        <span>
          {attempt.step === 'confirm'
            ? restartConfirmation(fmt.model(model))
            : attempt.step === 'done' || attempt.step === 'blocked'
              ? attempt.text
              : action.detail}
        </span>
      </div>
      {attempt.step === 'confirm' ? (
        <div className="guardian-action-buttons">
          <button type="button" disabled={!live} onClick={() => void send()}>
            Restart now
          </button>
          <button type="button" onClick={() => setAttempt({ step: 'idle' })}>
            Cancel
          </button>
        </div>
      ) : attempt.step === 'blocked' ? (
        <button type="button" onClick={() => navigate('now#controls')}>
          {SCREEN_BUTTONS['now#controls']}{' '}
          <ArrowRight size={15} aria-hidden="true" />
        </button>
      ) : attempt.step === 'done' ? null : (
        <button
          type="button"
          disabled={attempt.step !== 'idle' || !live}
          onClick={() => setAttempt({ step: 'confirm' })}
        >
          {attempt.step === 'sending' ? 'Sending…' : 'Restart…'}
        </button>
      )}
    </div>
  );
}
