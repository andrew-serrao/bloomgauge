'use client';
import {
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  useSyncExternalStore,
} from 'react';
import { Check, X } from 'lucide-react';
import {
  checklistIntro,
  checklistProgress,
  darkbloomChecklist,
  darkbloomSetupAnchor,
  seeSetupSteps,
  setupCardScreen,
  setupHiddenKey,
  setupStepsTarget,
  SHOW_DARKBLOOM_SETUP_EVENT,
  showDarkbloomSetup,
  takeSetupRequest,
  updateMacFirst,
  type DarkbloomSetupView,
} from '@/lib/darkbloom-setup';
import { smallMemoryNote } from '@/lib/setup-requirements';
import { NEW_SETUP_REQUIRES_27 } from '@/lib/macos27';
import { useAppNavigation } from './app-navigation';
import { DarkbloomSignIn } from './darkbloom-signin';
import { SoftwareUpdate } from './software-update';

/** What Overview's Darkbloom area shows now (getting-ready.tsx sets it), from any screen. */
export function useSetupCardOnScreen() {
  return useSyncExternalStore(
    setupCardScreen.subscribe,
    setupCardScreen.get,
    setupCardScreen.get,
  );
}

/** The "how" next to "Darkbloom needs setup": lands on the setup card Overview shows (Getting
 * ready, the consent or the checklist, opening the checklist if it's hidden). Not shown while
 * there's no card to land on. */
export function SetupStepsLink({
  className = 'text-link',
}: {
  className?: string;
}) {
  const { navigate } = useAppNavigation();
  const target = setupStepsTarget(useSetupCardOnScreen());
  if (!target) return null;
  return (
    <button
      type="button"
      className={className}
      onClick={() => showDarkbloomSetup(navigate)}
    >
      {seeSetupSteps} →
    </button>
  );
}

/** Where "See the setup steps" lands: the card scrolls into view and takes focus (a screen
 * reader reads its title), its outline lit for a moment. */
function landOnSetupCard(card: HTMLElement | null) {
  if (!card?.isConnected) return;
  card.scrollIntoView({ block: 'start', behavior: 'smooth' });
  if (!card.hasAttribute('tabindex')) card.setAttribute('tabindex', '-1');
  card.focus({ preventScroll: true });
  card.classList.remove('widget-flash');
  void card.offsetWidth; // restart the outline on a second press
  card.classList.add('widget-flash');
  setTimeout(() => card.classList.remove('widget-flash'), 1600);
}

/** For the Getting ready and consent cards: answer "See the setup steps", pressed while the
 * card shows or while Overview still read the setup. Returns the ref for the card's element. */
export function useSetupStepsAnswer() {
  const [card, setCard] = useState<HTMLElement | null>(null);
  useEffect(() => {
    if (!card) return;
    const answer = () => {
      if (takeSetupRequest())
        requestAnimationFrame(() => landOnSetupCard(card));
    };
    answer();
    window.addEventListener(SHOW_DARKBLOOM_SETUP_EVENT, answer);
    return () => window.removeEventListener(SHOW_DARKBLOOM_SETUP_EVENT, answer);
  }, [card]);
  return setCard;
}

/** Overview: what this Mac still needs before Darkbloom can pay it, ticking by itself. */
export function DarkbloomSetupCard({
  setup,
  memoryGB,
  note = null,
  inApp = true,
  onShown,
}: {
  setup: DarkbloomSetupView | null;
  memoryGB?: number | null;
  /** Why BloomGauge doesn't set this Darkbloom up itself (in-app setup leaves it alone). */
  note?: string | null;
  /** This page can run BloomGauge's own setup and sign-in (the Mac; false on the phone). */
  inApp?: boolean;
  /** Tells Overview's area whether the card is on screen (getting-ready.tsx). */
  onShown?: (shown: boolean) => void;
}) {
  const [hidden, setHidden] = useState(() => {
    try {
      return localStorage.getItem(setupHiddenKey) === 'true';
    } catch {
      return false;
    }
  });
  // Opened from "See the setup steps": shown even when hidden or already served.
  const [requested, setRequested] = useState(0);
  const card = useRef<HTMLElement>(null);
  const shown = !!setup && (setup.show || requested > 0) && !hidden;
  useLayoutEffect(() => {
    onShown?.(shown);
    return () => onShown?.(false);
  }, [onShown, shown]);
  const canOpen = !!setup;
  useEffect(() => {
    if (!canOpen) return;
    const show = () => {
      if (!takeSetupRequest()) return;
      setHidden(false);
      setRequested((n) => n + 1);
    };
    show(); // pressed while Overview still read the setup
    window.addEventListener(SHOW_DARKBLOOM_SETUP_EVENT, show);
    return () => window.removeEventListener(SHOW_DARKBLOOM_SETUP_EVENT, show);
  }, [canOpen]);
  useEffect(() => {
    if (requested) requestAnimationFrame(() => landOnSetupCard(card.current));
  }, [requested]);
  if (!setup || !shown) return null;
  const updateFirst = updateMacFirst(setup);
  // NEW_SETUP_REQUIRES_27 (lib/macos27.ts): the macOS step without the profile line.
  const rows = darkbloomChecklist(
    setup.steps,
    setup.model,
    updateFirst,
    NEW_SETUP_REQUIRES_27,
  );
  const memory = smallMemoryNote(memoryGB, !!setup.steps.installed);
  return (
    <section
      ref={card}
      id={darkbloomSetupAnchor}
      className="panel darkbloom-setup"
      aria-labelledby="darkbloom-setup-title"
    >
      <div className="darkbloom-setup-heading">
        <div>
          <h2 id="darkbloom-setup-title">Finish setting up Darkbloom</h2>
        </div>
        <span className="darkbloom-setup-progress">
          {checklistProgress(setup.steps, updateFirst)}
        </span>
        <button
          type="button"
          className="icon-button"
          aria-label="Hide the setup steps"
          title="Hide"
          onClick={() => {
            setHidden(true);
            setRequested(0);
            try {
              if (setup.show) localStorage.setItem(setupHiddenKey, 'true');
            } catch {
              /* Hidden for this session. */
            }
          }}
        >
          <X size={16} />
        </button>
      </div>
      <p className="darkbloom-setup-intro">
        This Mac earns once Darkbloom runs on it.{' '}
        {checklistIntro(updateFirst, inApp)}
      </p>
      {note && <p className="notice darkbloom-setup-memory">{note}</p>}
      {memory && <p className="notice darkbloom-setup-memory">{memory}</p>}
      <ol className="darkbloom-steps">
        {rows.map((row, i) => (
          <li key={row.id} className={row.done ? 'done' : undefined}>
            <span className="darkbloom-step-mark" aria-hidden>
              {row.done ? <Check size={15} /> : i + 1}
            </span>
            <div>
              <strong>
                {row.title}
                <span className="sr-only">{row.done ? ' (done)' : ''}</span>
              </strong>
              <p>{row.detail}</p>
              {row.id === 'macos' && <SoftwareUpdate tone="card" />}
              {/* The in-app sign-in where BloomGauge can run it (it shows only then). */}
              {row.id === 'signedIn' &&
                !row.done &&
                inApp &&
                setup.steps.installed && <DarkbloomSignIn source="why" />}
            </div>
          </li>
        ))}
      </ol>
      <p className="footnote">
        You can close this window: BloomGauge keeps checking from the menu bar.
      </p>
    </section>
  );
}
