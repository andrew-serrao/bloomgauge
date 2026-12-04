'use client';
// The switch readout card (1.61 G1), top of Control > Now: every model switch as six lights
// that fill in left to right, and the same six lights as the steady "is a model ready?"
// answer. One line under the lights says what is happening now; Details (a tap on a light, or
// the link) shows that light's steps, "All steps" adds their internal names, Log shows what
// BloomGauge saw. Every word comes from lib/switch-readout-view.ts, which the golden file
// pins; this file only draws, plays the motion and keeps the open/selected state.
import { ChevronDown } from 'lucide-react';
import {
  useEffect,
  useId,
  useReducer,
  useRef,
  useState,
  useSyncExternalStore,
} from 'react';
import {
  creditArrivals,
  type EarningsPulseData,
  type PulseCursor,
} from '@/lib/earnings-pulse';
import {
  focusLight,
  LIGHT_IDS,
  lightName,
  macNow,
  stateWord,
  type LightId,
  type LightState,
  type SwitchReadout,
} from '@/lib/switch-readout';
import { playReducer, startPlay } from '@/lib/switch-readout-play';
import {
  useSwitchReadout,
  type ReadoutReading,
} from '@/lib/switch-readout-store';
import {
  cardMode,
  isTicking,
  lightLabel,
  lightQueue,
  lightViews,
  logViews,
  readoutHeader,
  stepViews,
} from '@/lib/switch-readout-view';
import { usePageVisible } from '@/lib/use-page-visibility';
import { useScreenActive } from './app-navigation';
import { money, shortModel } from './shared';
import './switch-readout.css';

/** The longest one-shot motion (a caption rising for 3.5 s) and a little more. */
const SETTLE_MS = 4500;
const reducedQuery = '(prefers-reduced-motion: reduce)';
const subscribeReduced = (changed: () => void) => {
  const media = window.matchMedia(reducedQuery);
  media.addEventListener('change', changed);
  return () => media.removeEventListener('change', changed);
};
const useReducedMotion = () =>
  useSyncExternalStore(
    subscribeReduced,
    () => window.matchMedia(reducedQuery).matches,
    () => false,
  );

/** This device's clock for a reading: it ticks once a second while the words on screen
 * move by themselves (a running switch, a countdown, a success about to collapse) and
 * stops when they stop. Elapsed times are always computed against the Mac's clock from it
 * (macNow), never from this clock alone. */
export function useReadoutClock(reading: ReadoutReading | null) {
  const [nowMs, setNowMs] = useState(() => Date.now());
  useEffect(() => {
    if (!reading) return;
    const moving = () =>
      isTicking(
        reading.readout,
        macNow(reading.readout, reading.receivedAtMs, Date.now()),
      );
    if (!moving()) return;
    const timer = setInterval(() => {
      setNowMs(Date.now());
      if (!moving()) clearInterval(timer);
    }, 1000);
    return () => clearInterval(timer);
  }, [reading]);
  return nowMs;
}

const SVG = { viewBox: '0 0 24 24', 'aria-hidden': true } as const;
function Glyph({ state, id }: { state: LightState; id: LightId }) {
  switch (state) {
    case 'ok':
      return (
        <svg {...SVG}>
          <path d="M5.5 12.5l4.2 4.2L18.5 8" />
        </svg>
      );
    case 'bad':
      return (
        <svg {...SVG}>
          <path d="M7 7l10 10M17 7L7 17" />
        </svg>
      );
    case 'held':
      return (
        <svg {...SVG}>
          <path d="M9 6.5v11M15 6.5v11" />
        </svg>
      );
    case 'na':
      return (
        <svg {...SVG}>
          <path d="M8 12h8" />
        </svg>
      );
    case 'active':
      return <span className="rd-dot" />;
    default:
      // Not checked yet: an empty circle, except Earn, which carries its cent sign.
      return id === 'earn' ? (
        <svg {...SVG}>
          <path d="M15.5 8.6a4 4 0 1 0 0 6.8M12 5.5v13" />
        </svg>
      ) : null;
  }
}

/** What is drawn: the payload's lights, with the lights that turned green between two polls
 * filling in one at a time (lightQueue), and the one-shot motion that goes with a change
 * (lib/switch-readout-play.ts). With reduced motion, or on a new request, every change shows
 * at once and nothing plays. */
function useLightPlayer(readout: SwitchReadout, reduced: boolean) {
  const [play, dispatch] = useReducer(playReducer, readout, (r) =>
    startPlay(r.stages.map((s) => s.state)),
  );
  const drawn = useRef(play.shown);
  useEffect(() => {
    const target = readout.stages.map((s) => s.state);
    const quiet = readout.kind === 'ready' || readout.kind === 'checking';
    const draw = (index: number, animate: boolean) => {
      const to = target[index];
      drawn.current = drawn.current.map((s, i) => (i === index ? to : s));
      dispatch({
        type: 'draw',
        index,
        id: LIGHT_IDS[index],
        to,
        fact: readout.stages[index].fact,
        animate,
        quiet,
      });
    };
    // Every change goes through a timer, even the ones drawn at once: a frame at most.
    const pending = lightQueue(drawn.current, target).map((change) =>
      setTimeout(
        () => draw(change.index, !reduced),
        reduced ? 0 : change.delayMs,
      ),
    );
    return () => pending.forEach(clearTimeout);
  }, [readout, reduced]);
  // Motion ends by itself (animationend); this clears what never got to play, such as a
  // caption whose light was folded away, so it cannot replay later.
  const moving = play.bursts.length > 0 || Object.keys(play.fx).length > 0;
  useEffect(() => {
    if (!moving) return;
    const timer = setTimeout(() => dispatch({ type: 'settle' }), SETTLE_MS);
    return () => clearTimeout(timer);
  }, [moving, play.bursts, play.fx]);
  return { play, dispatch };
}

type View = 'steps' | 'log';

/** Control > Now, top: the readout card. Shows only while the screen is on and there is a
 * trustworthy reading; an older collector (no readout) shows nothing. `pulse`: the Pulse's
 * own credit arrivals play the Earn light's burst after a success; no other data. */
export function SwitchReadoutCard({ pulse }: { pulse?: EarningsPulseData }) {
  const active = useScreenActive();
  const visible = usePageVisible();
  const reading = useSwitchReadout('card', active && visible);
  if (!active || !reading) return null;
  // A new switch request is a new card: what was open, picked or playing is forgotten.
  return (
    <ReadoutCard
      key={reading.readout.id ?? 'steady'}
      reading={reading}
      pulse={pulse}
    />
  );
}

function ReadoutCard({
  reading,
  pulse,
}: {
  reading: ReadoutReading;
  pulse?: EarningsPulseData;
}) {
  const { readout } = reading;
  const reduced = useReducedMotion();
  const uid = useId();
  const nowMs = useReadoutClock(reading);
  const now = macNow(readout, reading.receivedAtMs, nowMs);

  const [open, setOpen] = useState(false);
  const [picked, setPicked] = useState<LightId | null>(null);
  const [all, setAll] = useState(false);
  const [view, setView] = useState<View>('steps');
  const [expanded, setExpanded] = useState(false);

  const header = readoutHeader(readout, now, { name: shortModel });
  const mode = cardMode(readout, now);
  // The card is left open while someone is reading its details.
  const compact = mode === 'compact' && !expanded && !open;
  const { play, dispatch } = useLightPlayer(readout, reduced);
  const lights = lightViews(readout, now, play.shown);
  const steady =
    readout.kind === 'ready' ||
    readout.kind === 'notready' ||
    readout.kind === 'checking';
  const focusId = focusLight(readout);
  const focus = picked ?? focusId;
  const hasLog = readout.log.length > 0;
  const showing: View = hasLog ? view : 'steps';

  // The Pulse's own credit arrival, after a success, plays on the Earn light.
  const credit = useRef<PulseCursor | null>(null);
  const earnDone = lights[5]?.state === 'ok' && !compact && !steady;
  useEffect(() => {
    if (!pulse) return;
    const live = pulse.status === 'live';
    const next = creditArrivals(credit.current, pulse, live);
    credit.current = next.cursor;
    if (!live || next.reset || !next.events.length) return;
    const microUsd = next.events.reduce((sum, e) => sum + e.microUsd, 0);
    if (!earnDone || reduced || microUsd <= 0) return;
    const timer = setTimeout(
      () =>
        dispatch({
          type: 'burst',
          index: 5,
          text: `+${money(microUsd / 1e6)}`,
        }),
      0,
    );
    return () => clearTimeout(timer);
  }, [pulse, earnDone, reduced, dispatch]);

  // The live region says a stage changed (the step, the light, the kind), not every
  // second of the countdown or every number in the line.
  const stage = `${readout.kind}|${readout.attempt}|${focusId}|${readout.now.sub}`;
  const [seenStage, setSeenStage] = useState(stage);
  const [said, setSaid] = useState('');
  if (stage !== seenStage) {
    const state = readout.stages.find((s) => s.id === focusId)?.state;
    setSeenStage(stage);
    setSaid(
      [
        header.title,
        state &&
          `${lightName(focusId, readout.kind)}: ${stateWord(state, readout.kind)}`,
        readout.now.text,
      ]
        .filter(Boolean)
        .join('. '),
    );
  }

  function pick(id: LightId) {
    if (open && picked === id) {
      setOpen(false);
      setPicked(null);
    } else {
      setPicked(id);
      setOpen(true);
    }
    setAll(false);
    setView('steps');
  }
  function toggleDetails() {
    if (open) setPicked(null);
    setOpen(!open);
  }

  const focusView = lights.find((l) => l.id === focus);
  const detailTitle =
    showing === 'log'
      ? 'What BloomGauge saw'
      : all
        ? 'All steps, grouped by light'
        : `${focusView?.name ?? ''} · ${focusView?.word ?? ''}${picked ? ' (pinned)' : ''}`;
  const steps =
    open && showing === 'steps' ? stepViews(readout, all ? null : focus) : [];
  const log = open && showing === 'log' ? logViews(readout) : [];

  return (
    <section
      className="switch-readout"
      aria-label="Model switch progress"
      data-tone={header.tone}
      data-kind={readout.kind}
      data-mode={compact ? 'compact' : 'full'}
      data-steady={steady}
    >
      {play.finale > 0 && (
        <span key={play.finale} className="rd-finale" aria-hidden="true" />
      )}
      <div className="rd-head">
        <div className="rd-headline">
          <span className="rd-chip">
            <i aria-hidden="true" />
            {header.chip}
          </span>
          <h3 className="rd-title">
            <Tidy text={header.title} />
          </h3>
          {header.sub && <SubLine text={header.sub} />}
        </div>
        {header.timer && (
          <div className="rd-clock">
            <div className="rd-timer">
              {header.timer}
              {play.glow > 0 && (
                <i key={play.glow} className="rd-glow" aria-hidden="true" />
              )}
            </div>
            {header.timerCaption && (
              <div className="rd-timer-note">{header.timerCaption}</div>
            )}
          </div>
        )}
        {mode === 'compact' && !open && (
          <button
            type="button"
            className="rd-toggle"
            aria-expanded={!compact}
            aria-label="Show or hide the lights"
            onClick={() => setExpanded(!expanded)}
          >
            <ChevronDown aria-hidden="true" />
          </button>
        )}
      </div>
      {readout.prior &&
        (readout.kind === 'restoring' || readout.kind === 'restored') && (
          <p className="rd-prior">
            <i aria-hidden="true" />
            <span>
              <Tidy text={readout.prior.text} />
            </span>
          </p>
        )}
      {/* The one-line card's dots only while a light needs reading (pass 3: six unlabelled
          green dots said nothing the title doesn't). The chevron still opens the labelled
          lights. */}
      {compact && lights.some((l) => l.state !== 'ok' && l.state !== 'na') && (
        <MiniDots states={lights.map((l) => l.state)} />
      )}
      {!compact && (
        <div className="rd-body">
          <ul className="rd-track" aria-label="The six lights">
            {lights.map((light, i) => (
              <li key={light.id}>
                <button
                  type="button"
                  className={`rd-stage${play.fx[i] ? ` ${play.fx[i]}` : ''}`}
                  data-s={light.state}
                  data-note={light.note}
                  aria-label={lightLabel(light)}
                  aria-describedby={`${uid}-${light.id}`}
                  aria-pressed={open && picked === light.id}
                  onClick={() => pick(light.id)}
                  onAnimationEnd={(e) => {
                    if (
                      e.animationName === 'rd-ping' ||
                      e.animationName === 'rd-shake'
                    ) {
                      dispatch({ type: 'fxEnd', index: i });
                    }
                  }}
                >
                  <span className="rd-node">
                    <Glyph state={light.state} id={light.id} />
                  </span>
                  <span className="rd-label">{light.name}</span>
                  <span className="rd-time" aria-hidden="true">
                    {light.time}
                  </span>
                  <span className="rd-fact" id={`${uid}-${light.id}`}>
                    {light.fact}
                  </span>
                  {play.bursts
                    .filter((b) => b.index === i)
                    .map((b) => (
                      <span
                        key={b.key}
                        className="rd-burst"
                        data-t={b.tone}
                        aria-hidden="true"
                        onAnimationEnd={() =>
                          dispatch({ type: 'burstEnd', key: b.key })
                        }
                      >
                        {b.text}
                      </span>
                    ))}
                </button>
              </li>
            ))}
          </ul>
          {readout.now.text && (
            <div className="rd-now">
              <b>
                <Tidy text={readout.now.text} />
              </b>
              {readout.now.sub && (
                <small>
                  <Tidy text={readout.now.sub} />
                </small>
              )}
            </div>
          )}
          <button
            type="button"
            className="rd-link rd-more"
            aria-expanded={open}
            onClick={toggleDetails}
          >
            {open ? 'Hide details' : 'Details'}
          </button>
          {open && (
            <div className="rd-details">
              <div className="rd-details-head">
                <span className="rd-details-title">{detailTitle}</span>
                <span className="rd-details-tools">
                  {picked && showing === 'steps' && (
                    <button
                      type="button"
                      className="rd-link"
                      onClick={() => setPicked(null)}
                    >
                      Follow live
                    </button>
                  )}
                  {showing === 'steps' && (
                    <button
                      type="button"
                      className="rd-link"
                      onClick={() => setAll(!all)}
                    >
                      {all ? 'This light only' : 'All steps'}
                    </button>
                  )}
                  {hasLog && (
                    <span className="rd-seg">
                      <button
                        type="button"
                        aria-pressed={showing === 'steps'}
                        onClick={() => setView('steps')}
                      >
                        Steps
                      </button>
                      <button
                        type="button"
                        aria-pressed={showing === 'log'}
                        onClick={() => setView('log')}
                      >
                        Log
                      </button>
                    </span>
                  )}
                </span>
              </div>
              {showing === 'steps' ? (
                <ul className="rd-steps">
                  {steps.map((step) => (
                    <li key={step.id} className="rd-step" data-s={step.state}>
                      <i className="rd-d" aria-hidden="true" />
                      <div>
                        <b>
                          <span className="rd-num">{step.step}</span>
                          {step.label}
                        </b>
                        {step.detail && (
                          <p>
                            <Tidy text={step.detail} />
                          </p>
                        )}
                        {all && <code>{step.code}</code>}
                      </div>
                      {step.time && (
                        <span className="rd-step-time">{step.time}</span>
                      )}
                    </li>
                  ))}
                </ul>
              ) : log.length ? (
                <ul className="rd-log">
                  {log.map((entry, i) => (
                    <li key={`${entry.time}-${i}`}>
                      <span className="rd-log-time">{entry.time}</span>
                      <div>
                        <b>
                          <Tidy text={entry.title} />
                        </b>
                        {entry.text && (
                          <p>
                            <Tidy text={entry.text} />
                          </p>
                        )}
                      </div>
                    </li>
                  ))}
                </ul>
              ) : (
                <p className="rd-empty">Nothing yet</p>
              )}
            </div>
          )}
        </div>
      )}
      <output className="sr-only" aria-live="polite">
        {said}
      </output>
    </section>
  );
}

/** Words that wrap only between words: a clock time ("5:32:21 PM") and a hyphenated name
 * ("GPT-OSS") each stay whole instead of splitting across two lines on a narrow screen. The
 * words are not changed. */
const WHOLE = /(\d{1,2}:\d{2}(?::\d{2})?\s[AP]M|\S+-\S+)/;
export function Tidy({ text }: { text: string }) {
  return (
    <>
      {text.split(WHOLE).map((part, i) =>
        i % 2 ? (
          <span key={i} className="rd-nowrap">
            {part}
          </span>
        ) : (
          part
        ),
      )}
    </>
  );
}

/** The sub line ("You picked it in Manual · 4:46:48 PM"). */
function SubLine({ text }: { text: string }) {
  return (
    <p className="rd-sub">
      <Tidy text={text} />
    </p>
  );
}

/** The six small dots, with a short line between them that is green once the light before
 * it is done: the one-line card and the Overview strip. Not read out (the words say it). */
export function MiniDots({ states }: { states: readonly LightState[] }) {
  return (
    <div className="rd-mini" aria-hidden="true">
      {states.map((state, i) => (
        <span key={i} className="rd-mini-cell">
          {i > 0 && <u data-s={states[i - 1] === 'ok' ? 'ok' : ''} />}
          <i data-s={state} />
        </span>
      ))}
    </div>
  );
}
