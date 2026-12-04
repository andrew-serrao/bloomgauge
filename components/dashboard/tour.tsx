'use client';
import './tour.css';
import {
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type KeyboardEvent,
} from 'react';
import { ArrowRight, Compass } from 'lucide-react';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogTitle,
} from '@/components/ui/dialog';
import { usePageVisible } from '@/lib/use-page-visibility';
import { NavRow } from './std-rows';
import { viewText } from '@/lib/view-mode';
import {
  setViewMode,
  startOnSimple,
  useViewMode,
} from '@/lib/view-mode-store';
import { useOverviewCard } from '@/lib/overview-cards';
import {
  TOUR_CHAPTERS,
  tourProof,
  tourStepAt,
  tourText,
} from '@/lib/tour-content';
import {
  closeTour,
  finishTourChapter,
  hideTourWelcome,
  openTour,
  useTourRequest,
  useTourState,
  useTourWelcomeWanted,
  type TourRequest,
} from '@/lib/tour-store';
import { LitPieces, TourExampleScreen } from './tour-screens';

// The tour: a sheet that walks through the app one piece at a time. Each step
// lights one piece of an example screen (tour-screens.tsx, made-up numbers) and says what it is,
// when to use it, what a new Mac sees, and, closed, how it works. Opened from the More hub, the
// Overview menu, "Tour this screen" on Overview and Analysis › Models, and the welcome card on Overview.
// It is never a pop-up: nothing opens it but a tap. Progress is kept in this browser only
// (lib/tour-state.ts) and nothing is sent anywhere.

function reducedMotion() {
  try {
    return window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  } catch {
    return false;
  }
}

/** Slide the example so its first lit piece sits near the top of the frame (`.tx-view`). */
function placeLit(frame: HTMLElement, content: HTMLElement, animate: boolean) {
  const before = Number(content.dataset.y ?? 0);
  content.style.transition = 'none';
  content.style.transform = 'translateY(0)';
  const first = content.querySelector<HTMLElement>('.on');
  let y = 0;
  if (first) {
    const top =
      first.getBoundingClientRect().top - content.getBoundingClientRect().top;
    y = Math.max(
      0,
      Math.min(
        top - 20,
        Math.max(0, content.scrollHeight - frame.clientHeight),
      ),
    );
  }
  content.style.transform = `translateY(-${before}px)`;
  void content.offsetHeight;
  content.style.transition =
    animate && !reducedMotion() ? 'transform 0.35s ease' : 'none';
  content.style.transform = `translateY(-${y}px)`;
  content.dataset.y = String(y);
}

/** One run of the tour. The sheet remounts it for every request (key), so it starts clean. */
function TourRun({
  request,
  guardian,
}: {
  request: TourRequest;
  guardian: boolean;
}) {
  const { route, screenOnly } = request;
  const [at, setAt] = useState(request.at);
  // The calendar's dates: the real ones, fixed for the run.
  const [today] = useState(() => new Date());
  const state = useTourState();
  const popup = useRef<HTMLDivElement>(null);
  const coachBody = useRef<HTMLDivElement>(null);
  const next = useRef<HTMLButtonElement>(null);
  const view = useRef<HTMLDivElement>(null);
  const inner = useRef<HTMLDivElement>(null);
  const seen = useRef(new Set<string>());

  const ref = route[at];
  const chapter = TOUR_CHAPTERS[ref.chapter];
  const step = tourStepAt(ref);
  const proof = tourProof(step, guardian);
  const lit = step.focus === 'cards' ? [] : step.focus;
  const last = at === route.length - 1;
  // The steps in this chapter that the run plays: the dots and "3 of 8".
  const mates = route
    .map((r, index) => ({ r, index }))
    .filter(({ r }) => screenOnly || r.chapter === ref.chapter);
  const position = mates.findIndex(({ index }) => index === at) + 1;

  // A chapter counts once every one of its steps was on screen (in any run).
  useEffect(() => {
    seen.current.add(`${ref.chapter}:${ref.step}`);
    const all = chapter.steps.every((_, s) =>
      seen.current.has(`${ref.chapter}:${s}`),
    );
    if (all) finishTourChapter(chapter.id);
  }, [ref.chapter, ref.step, chapter]);

  // Bring the lit piece into the picture: the example slides up so it sits near the top. The
  // frame's height follows the screen, so a turned phone or a resized window places it again.
  useLayoutEffect(() => {
    if (view.current && inner.current)
      placeLit(view.current, inner.current, true);
  }, [at]);
  useEffect(() => {
    const frame = view.current;
    const content = inner.current;
    if (!frame || !content || typeof ResizeObserver === 'undefined') return;
    const watch = new ResizeObserver(() => placeLit(frame, content, false));
    watch.observe(frame);
    return () => watch.disconnect();
  }, []);
  // A new step starts at the top: of the sheet (wide screens, where the whole sheet scrolls) and
  // of the words (phones, where only they scroll), and its chapter chip is in view.
  useEffect(() => {
    popup.current?.scrollTo({ top: 0 });
    coachBody.current?.scrollTo({ top: 0 });
    popup.current
      ?.querySelector('.tour-chapters [aria-pressed="true"]')
      ?.scrollIntoView({ block: 'nearest', inline: 'nearest' });
  }, [at]);

  const go = (to: number) => setAt(Math.min(route.length - 1, Math.max(0, to)));
  function onKeyDown(event: KeyboardEvent) {
    const tag = (event.target as HTMLElement | null)?.tagName;
    if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return;
    if (event.key === 'ArrowRight' && !last) go(at + 1);
    else if (event.key === 'ArrowLeft') go(at - 1);
  }

  return (
    <DialogContent
      ref={popup}
      className="tour-sheet"
      initialFocus={next}
      onKeyDown={onKeyDown}
    >
      <div className="tour-head">
        <div className="tour-title-row">
          <DialogTitle>
            {screenOnly ? tourText.thisScreen : tourText.title}
          </DialogTitle>
        </div>
        <DialogDescription className="sr-only">
          Short steps that explain the screens, with example numbers.
        </DialogDescription>
        {!screenOnly && (
          <div className="tour-chapters" role="group" aria-label="Chapters">
            {TOUR_CHAPTERS.map((c, index) => (
              <button
                key={c.id}
                type="button"
                aria-pressed={index === ref.chapter}
                onClick={() => go(route.findIndex((r) => r.chapter === index))}
              >
                {c.name}
                <small>
                  {c.steps.length} step{c.steps.length === 1 ? '' : 's'}
                  {state.done.includes(c.id) ? ' · done' : ''}
                </small>
              </button>
            ))}
          </div>
        )}
      </div>
      <div className="tour-body">
        <div className="tour-picture">
          <div className="tx-phone" aria-hidden="true" inert>
            <div
              ref={view}
              className={`tx-view${step.focus === 'cards' ? ' cards' : ''}`}
              data-focus={lit.length ? 'on' : 'off'}
            >
              <div ref={inner} className="tx-inner">
                <LitPieces value={lit}>
                  <TourExampleScreen
                    example={step.example}
                    today={today}
                    guardian={guardian}
                  />
                </LitPieces>
              </div>
            </div>
          </div>
          <p className="tour-example-note">{tourText.exampleNote}</p>
        </div>
        <div className="tour-coach">
          <div className="tour-coach-pane">
            <div ref={coachBody} className="tour-coach-body" aria-live="polite">
              <div className="tour-kick">
                {screenOnly ? tourText.thisScreen : chapter.name} · {position}{' '}
                of {mates.length}
              </div>
              <h3>{step.title}</h3>
              {step.what && <p>{step.what}</p>}
              {step.list && (
                <ol>
                  {step.list.map((item) => (
                    <li key={item}>{item}</li>
                  ))}
                </ol>
              )}
              <p className="tour-use">
                <b>{tourText.whenToUse}</b> {step.use}
              </p>
              {step.newMac && (
                <div className="tour-newmac">
                  <span className="tour-chip">{tourText.newMac}</span>
                  <span>{step.newMac}</span>
                </div>
              )}
              {proof && (
                <details key={`${ref.chapter}:${ref.step}`}>
                  <summary>{tourText.howItWorks}</summary>
                  <p>{proof}</p>
                </details>
              )}
            </div>
            <div className="tour-coach-foot">
              <div className="tour-dots" role="group" aria-label="Steps">
                {mates.map(({ r, index }, n) => (
                  <button
                    key={`${r.chapter}:${r.step}`}
                    type="button"
                    aria-label={`Step ${n + 1}: ${tourStepAt(r).title}`}
                    aria-current={index === at ? 'true' : undefined}
                    onClick={() => go(index)}
                  />
                ))}
              </div>
              <div className="tour-nav">
                <button
                  type="button"
                  disabled={at === 0}
                  onClick={() => go(at - 1)}
                >
                  {tourText.back}
                </button>
                <button
                  ref={next}
                  type="button"
                  className="primary"
                  onClick={() => (last ? closeTour() : go(at + 1))}
                >
                  {last ? tourText.done : tourText.next}
                </button>
              </div>
            </div>
          </div>
        </div>
      </div>
    </DialogContent>
  );
}

/**
 * The one tour sheet, mounted once on the dashboard. openTour() shows it. `guardian`: this
 * build has the Guardian parts (optional-parts.tsx; private for now), which the text names;
 * a build without them leaves them out. Passed in so this file never imports the optional
 * parts, which import the navigation, which imports this file's Tour row.
 */
export function TourSheet({ guardian }: { guardian: boolean }) {
  const request = useTourRequest();
  return (
    <Dialog
      open={request !== null}
      onOpenChange={(open) => {
        if (!open) closeTour();
      }}
    >
      {request && (
        <TourRun key={request.id} request={request} guardian={guardian} />
      )}
    </Dialog>
  );
}

/** The More hub's Tour row (a standard row, as the hub's others). */
export function TourHubRow() {
  const { done } = useTourState();
  const finished = TOUR_CHAPTERS.filter((c) => done.includes(c.id)).length;
  return (
    <NavRow
      label={tourText.title}
      line={
        finished
          ? tourText.rowProgress(finished, TOUR_CHAPTERS.length)
          : tourText.rowDetail
      }
      onClick={() => openTour()}
    />
  );
}

/** "Tour this screen": a link on Overview and Analysis › Models. */
export function TourThisScreenLink({ screen }: { screen: string }) {
  return (
    <button
      type="button"
      className="text-link"
      onClick={() => openTour({ screen })}
    >
      {tourText.thisScreen}
    </button>
  );
}

/** The Overview ⋯ menu's item. `close` folds the menu first. */
export function TourMenuItem({
  screen,
  close,
}: {
  screen: string;
  close: () => void;
}) {
  return (
    <button
      type="button"
      role="menuitem"
      onClick={() => {
        close();
        openTour({ screen });
      }}
    >
      {tourText.thisScreen}
    </button>
  );
}

/**
 * The welcome card on Overview: first thing a new Mac sees while its model downloads, then one
 * card until it is used or put off ("Later" hides it for a day). An attention card, so the
 * optional one-time cards wait while it shows (lib/overview-cards.ts).
 */
export function TourWelcomeCard({
  active,
  waiting,
}: {
  /** Overview is the screen on show. */
  active: boolean;
  /** Darkbloom's setup card is on screen: the Mac is still getting ready. */
  waiting: boolean;
}) {
  const wanted = useTourWelcomeWanted();
  const pageVisible = usePageVisible();
  const shown = active && pageVisible && wanted;
  useOverviewCard('tour-welcome', shown);
  if (!shown) return null;
  return (
    <section className="tour-card" aria-label={tourText.cardTitle}>
      <Compass size={18} aria-hidden="true" />
      {/* 1.62 polish: no eyebrow; "While you wait" leads the line instead. While the setup
          card shows, its step is the screen's one filled button, so Start is outline. */}
      <div className="tour-card-copy">
        <strong>{tourText.cardTitle}</strong>
        <p>
          {waiting && `${tourText.cardWaiting}: `}
          {tourText.cardBody}
        </p>
      </div>
      <div className="tour-card-actions">
        <button
          type="button"
          className={waiting ? undefined : 'primary'}
          onClick={() => openTour()}
        >
          {tourText.start}
        </button>
        <button type="button" onClick={hideTourWelcome}>
          {tourText.later}
        </button>
      </div>
    </section>
  );
}

/**
 * Simple or Full (lib/view-mode.ts), chosen in the setup step. A new Mac starts on Simple
 * (the step saves it as it shows), so skipping the tour keeps Simple. Radio inputs, not
 * buttons: the step's only buttons stay Skip and Start.
 */
function ViewChoice() {
  const mode = useViewMode();
  useEffect(() => startOnSimple(), []);
  return (
    <fieldset className="tour-setup-view">
      <legend>{viewText.tourTitle}</legend>
      {(
        [
          ['simple', viewText.simple, viewText.simpleBody],
          ['full', viewText.full, viewText.fullBody],
        ] as const
      ).map(([id, name, body]) => (
        <label key={id}>
          <input
            type="radio"
            name="bloom-view"
            checked={mode === id}
            onChange={() => setViewMode(id)}
          />
          <span>
            <strong>{name}</strong>
            <span>{body}</span>
          </span>
        </label>
      ))}
      <p>{viewText.change}</p>
    </fieldset>
  );
}

/**
 * The tour as a step of first-launch setup (first-launch.tsx), for a new Mac, before the setup
 * screens: recommended, with a plain Skip. `useSetupTourStep` (lib/tour-store.ts) says when it
 * shows and keeps it up while the sheet is open. The sheet is mounted here because the
 * dashboard, which carries the usual one, is not on screen during setup. The words and the
 * main button use setup's own look (app/globals.css); the chapter list and the Skip button,
 * which is a real button and not a faint link, are new (tour.css).
 */
export function TourSetupStep({
  guardian,
  onStart,
  onSkip,
}: {
  guardian: boolean;
  onStart: () => void;
  onSkip: () => void;
}) {
  return (
    <>
      <div className="eyebrow tour-setup-eyebrow">{tourText.setupEyebrow}</div>
      <h1>{tourText.setupTitle}</h1>
      <p>{tourText.setupBody}</p>
      <ul className="tour-setup-chapters" aria-label="The chapters">
        {TOUR_CHAPTERS.map((chapter) => (
          <li key={chapter.id}>
            <strong>{chapter.name}</strong>
            <span>{tourText.steps(chapter.steps.length)}</span>
          </li>
        ))}
      </ul>
      <ViewChoice />
      <p className="tour-setup-time">
        {tourText.setupTime} {tourText.setupNote}
      </p>
      <div className="setup-actions">
        <button type="button" className="tour-setup-skip" onClick={onSkip}>
          {tourText.setupSkip}
        </button>
        <button type="button" className="setup-primary" onClick={onStart}>
          {tourText.setupStart}
          <ArrowRight size={18} />
        </button>
      </div>
      <TourSheet guardian={guardian} />
    </>
  );
}
