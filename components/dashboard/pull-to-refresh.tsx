'use client';
import {
  useEffect,
  useRef,
  useState,
  useSyncExternalStore,
  type CSSProperties,
} from 'react';
import { ArrowDown, Check, CircleAlert, LoaderCircle } from 'lucide-react';
import { useAppNavigation } from './app-navigation';
import {
  getRefreshState,
  requestRefresh,
  subscribeRefreshState,
} from '@/lib/refresh-signal';
import {
  idlePull,
  pullBlocked,
  pullCancel,
  pullEnd,
  pullMove,
  pullOverlayOpen,
  pullStart,
  pullView,
  type PullGesture,
} from '@/lib/pull-to-refresh';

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

/** The app-wide refresh: running, and how the last one went. */
export const useRefreshState = () =>
  useSyncExternalStore(subscribeRefreshState, getRefreshState, getRefreshState);

const ring = 2 * Math.PI * 9;

/** Phone layout only. Pull down at the top of a screen to refetch every card on it;
 * the indicator also shows a refresh started from the status panel. */
export function PullToRefresh({ paused }: { paused: boolean }) {
  const { mobile, scrollRoot } = useAppNavigation();
  const reduced = useReducedMotion();
  const refresh = useRefreshState();
  const [gesture, setGesture] = useState<PullGesture>(idlePull);
  // The clock the view is computed at: set when a refresh starts or ends, and when
  // the view says it will change by itself (spinner minimum, "Updated" fading).
  const [now, setNow] = useState(() => Date.now());
  const live = useRef<PullGesture>(idlePull);
  useEffect(() => subscribeRefreshState(() => setNow(Date.now())), []);

  useEffect(() => {
    const root = scrollRoot.current;
    if (!mobile || paused || !root) return;
    const update = (next: PullGesture) => {
      if (next === live.current) return;
      live.current = next;
      setGesture(next);
    };
    const atTop = () => root.scrollTop <= 0;
    // A touch that closes a popover (the status panel closes on pointerdown) is
    // not a pull: note what was open before anything closed.
    let overlayAtDown = false;
    const down = (event: PointerEvent) => {
      if (event.pointerType === 'touch')
        overlayAtDown = pullOverlayOpen(document);
    };
    const start = (event: TouchEvent) => {
      const touch = event.touches[0];
      if (!touch) return;
      update(
        pullStart(live.current, {
          x: touch.clientX,
          y: touch.clientY,
          touches: event.touches.length,
          atTop: atTop(),
          blocked: overlayAtDown || pullBlocked(event.target, root),
          busy: getRefreshState().running,
        }),
      );
    };
    const move = (event: TouchEvent) => {
      const touch = event.touches[0];
      if (!touch || !live.current.tracking) return;
      const result = pullMove(live.current, {
        x: touch.clientX,
        y: touch.clientY,
        touches: event.touches.length,
        atTop: atTop(),
        cancelable: event.cancelable,
      });
      // Holding off native scrolling for this touch also keeps Safari's own
      // pull-to-reload (and its bounce) out of it.
      if (result.prevent) event.preventDefault();
      update(result.gesture);
    };
    const end = (event: TouchEvent) => {
      if (event.touches.length) return;
      overlayAtDown = false;
      const result = pullEnd(live.current);
      update(result.gesture);
      if (result.refresh) void requestRefresh();
    };
    const cancel = () => {
      overlayAtDown = false;
      update(pullCancel(live.current));
    };
    // Only a touchmove listener that can cancel scrolling makes the browser wait for
    // script before it scrolls. Keep that one attached only while the page is at the
    // top, so ordinary scrolling further down never waits on the dashboard.
    let blocking = false;
    const holdAtTop = () => {
      const wanted = atTop() || live.current.tracking;
      if (wanted === blocking) return;
      blocking = wanted;
      if (wanted) root.addEventListener('touchmove', move, { passive: false });
      else root.removeEventListener('touchmove', move);
    };
    holdAtTop();
    window.addEventListener('pointerdown', down, {
      capture: true,
      passive: true,
    });
    root.addEventListener('scroll', holdAtTop, { passive: true });
    root.addEventListener('touchstart', start, { passive: true });
    root.addEventListener('touchend', end, { passive: true });
    root.addEventListener('touchcancel', cancel, { passive: true });
    return () => {
      window.removeEventListener('pointerdown', down, { capture: true });
      root.removeEventListener('scroll', holdAtTop);
      root.removeEventListener('touchstart', start);
      root.removeEventListener('touchmove', move);
      root.removeEventListener('touchend', end);
      root.removeEventListener('touchcancel', cancel);
      live.current = idlePull;
      setGesture(idlePull);
    };
  }, [mobile, paused, scrollRoot]);

  const view = pullView(gesture, refresh, now, reduced);
  useEffect(() => {
    if (view.nextChangeAt == null) return;
    const timer = setTimeout(
      () => setNow(Date.now()),
      Math.max(0, view.nextChangeAt - Date.now()) + 20,
    );
    return () => clearTimeout(timer);
  }, [view.nextChangeAt]);

  if (!mobile) return null;
  const pulling = view.phase === 'pulling' || view.phase === 'armed';
  return (
    <>
      <div
        className={`pull-refresh pull-refresh-${view.phase} pull-refresh-${view.tone}${gesture.engaged ? ' is-dragging' : ''}`}
        style={
          {
            '--pull-offset': `${view.offset}px`,
            '--pull-progress': view.progress,
          } as CSSProperties
        }
        aria-hidden="true"
        data-pull-phase={view.phase}
      >
        <div className="pull-refresh-pill">
          <span className="pull-refresh-icon">
            {pulling ? (
              <>
                <svg viewBox="0 0 24 24" className="pull-refresh-ring">
                  <circle cx="12" cy="12" r="9" className="track" />
                  <circle
                    cx="12"
                    cy="12"
                    r="9"
                    className="fill"
                    strokeDasharray={ring}
                    strokeDashoffset={ring * (1 - view.progress)}
                  />
                </svg>
                <ArrowDown size={13} className="pull-refresh-arrow" />
              </>
            ) : view.phase === 'refreshing' ? (
              <LoaderCircle size={18} className="pull-refresh-spinner" />
            ) : view.tone === 'warn' ? (
              <CircleAlert size={17} />
            ) : (
              <Check size={17} />
            )}
          </span>
          <span className="pull-refresh-label">{view.label}</span>
        </div>
      </div>
      <output className="sr-only" aria-live="polite">
        {view.announce}
      </output>
    </>
  );
}
