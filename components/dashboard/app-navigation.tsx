'use client';
import {
  createContext,
  memo,
  useContext,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  useSyncExternalStore,
  type ReactNode,
  type RefObject,
} from 'react';
import {
  ChartLine,
  CircleDollarSign,
  SlidersHorizontal,
  Ellipsis,
} from 'lucide-react';
import { ScreenErrorBoundary } from './screen-error';
import { setSupportContext } from '@/lib/support-issues';
import { bindMobileViewport } from '@/lib/mobile-viewport';
import { countFeature, countScreen } from '@/lib/feature-counts';
import {
  legacyScreen,
  legacyTab,
  splitScreenTarget,
} from '@/lib/legacy-screens';
import { scrollWhenShown } from '@/lib/scroll-when-shown';
import { tourText } from '@/lib/tour-content';
import { pagesForMode, type ViewMode } from '@/lib/view-mode';
import { useViewMode } from '@/lib/view-mode-store';
import { TourHubRow } from './tour';
import { FoldRow, NavRow, StdRows } from './std-rows';

const appSections = [
  {
    id: 'earnings',
    label: 'Earnings',
    icon: CircleDollarSign,
    // 1.63: the first page is the home (`overview`, "Overview" since Oct 20 so it doesn't read like All Macs); "Earnings detail" is the old
    // Charts page (id unchanged); "All Macs" is the old My Macs tab, folded in.
    pages: [
      ['overview', 'Overview'],
      ['charts', 'Earnings detail'],
      ['machines', 'All Macs'],
    ],
  },
  {
    id: 'models',
    // "Control" since 1.60 (Andrew, Oct 14: "I think control is fine"); the id stays.
    // Since 1.63 Analysis is its own tab (below), no longer a page here.
    label: 'Control',
    icon: SlidersHorizontal,
    pages: [
      ['now', 'Now'],
      ['rule', 'Manager Switching Rules'],
    ],
  },
  {
    // 1.63 (Andrew, Oct 18): Models (the `history` page since 1.61), Network and Activity, the
    // last two from More. Oct 19: Demand and Network are one tab, Network.
    id: 'analysis',
    label: 'Analysis',
    icon: ChartLine,
    pages: [
      ['history', 'Models'],
      ['network', 'Network'],
      ['activity', 'Activity'],
    ],
  },
  {
    id: 'more',
    label: 'More',
    icon: Ellipsis,
    pages: [
      ['tools', 'More'],
      ['this-mac', 'This Mac'],
      ['why', 'Why not earning?'],
      ['help', 'Help'],
      ['settings', 'Settings'],
      // Advanced (one closed row on the More hub): ids unchanged from earlier builds.
      ['diagnostics', 'Diagnostics'],
      ['processes', 'Processes'],
      ['sources', 'Sources'],
    ],
  },
] as const;
export type Screen = (typeof appSections)[number]['pages'][number][0];
/** A screen, or a card on it the page scrolls to (and opens, when it folds): `charts#credits`. */
export type ScreenTarget = Screen | `${Screen}#${string}`;
/** More › Advanced: reached from the hub's closed row, never from the tab strip. */
export const advancedScreens: readonly Screen[] = [
  'diagnostics',
  'processes',
  'sources',
];
// Screens only some builds have ("Why not earning?" is Guardian's, private for now): listed
// and reachable once optional-parts.tsx finds their module, which it does before the first
// render.
const optionalScreens: readonly Screen[] = ['why'];
const enabledScreens = new Set<Screen>();
export function enableScreen(screen: Screen) {
  enabledScreens.add(screen);
}
const hasScreen = (id: Screen) =>
  !optionalScreens.includes(id) || enabledScreens.has(id);
/** This build has the screen ("Why not earning?" only where Guardian is). */
export const screenAvailable = (id: Screen) => hasScreen(id);
const validScreen = (value: string | null): value is Screen =>
  appSections.some((section) =>
    section.pages.some(([id]) => id === value && hasScreen(id)),
  );
const sectionFor = (screen: Screen) =>
  appSections.find((s) => s.pages.some(([id]) => id === screen))!;
/** Which mounted tab content renders the screen (app/page.tsx <TabsContent>): the Models
 * tab's data (`optimizer`; Network reads its labels and When it pays) or the Mac
 * snapshot (`mac`). */
const parentFor = (screen: Screen) =>
  ['now', 'history', 'network', 'rule', 'diagnostics'].includes(screen)
    ? 'optimizer'
    : 'mac';
/** The sub-tab strip: Earnings, Control and Analysis show their pages (Simple drops some, see
 * lib/view-mode.ts); More shows none (its hub lists them, and every More screen has a
 * "← More" button instead). */
const primaryPages = (screen: Screen, mode: ViewMode) => {
  const section = sectionFor(screen);
  return section.id === 'more'
    ? []
    : pagesForMode(
        section.pages as readonly (readonly [Screen, string])[],
        mode,
        screen,
      );
};
const subscribe = (change: () => void) => {
  const media = window.matchMedia('(max-width: 680px)');
  media.addEventListener('change', change);
  return () => media.removeEventListener('change', change);
};
const mobileSnapshot = () => window.matchMedia('(max-width: 680px)').matches;
/** The card a navigation asked for (`screen#section`); `nonce` changes per request so a
 * folded card opens again when asked again. */
type SectionRequest = { screen: Screen; id: string; nonce: number };
type Navigation = {
  mobile: boolean;
  screen: Screen;
  tab: string;
  /** The last card asked for by a navigation (`charts#credits`), if any. */
  section: SectionRequest | null;
  navigate: (target: ScreenTarget) => void;
  selectTab: (tab: string) => void;
  visible: (screen: Screen) => boolean;
  selectSection: (section: (typeof appSections)[number]) => void;
  scrollRoot: RefObject<HTMLElement | null>;
};
const Context = createContext<Navigation | null>(null);
export const useAppNavigation = () => useContext(Context)!;
const ScreenActivity = createContext(true);
export const useScreenActive = () => useContext(ScreenActivity);
/** A changing number each time a navigation asks for this card (0 until it does), so a card
 * that folds can open itself: `useEffect(() => { if (asked) setOpen(true); }, [asked])`. */
export function useRequestedSection(id: string): number {
  const { section } = useAppNavigation();
  return section?.id === id ? section.nonce : 0;
}

/** A closed row that opens itself when a navigation asks for its id (`activity#sessions`).
 * What it holds mounts only while it is open. */
export function RequestedDetails({
  id,
  summary,
  className = '',
  children,
}: {
  id: string;
  summary: ReactNode;
  className?: string;
  children: ReactNode;
}) {
  const asked = useRequestedSection(id);
  const [open, setOpen] = useState(false);
  useEffect(() => {
    if (asked) setOpen(true);
  }, [asked]);
  return (
    <details
      id={id}
      className={`advanced-analysis ${className}`}
      open={open}
      onToggle={(event) => setOpen(event.currentTarget.open)}
    >
      <summary>{summary}</summary>
      {open && children}
    </details>
  );
}

/** The screen (and card) a target of any age opens now, or null when the screen is not in
 * this build. */
function resolveTarget(target: string | null): {
  screen: Screen;
  section: string | null;
} | null {
  const moved = legacyScreen(target);
  if (moved == null) return null;
  const { screen, section } = splitScreenTarget(moved);
  return validScreen(screen) ? { screen, section } : null;
}

export function AppNavigationProvider({ children }: { children: ReactNode }) {
  const mobile = useSyncExternalStore(subscribe, mobileSnapshot, () => false);
  const [initial] = useState<{ screen: Screen; section: string | null }>(() => {
    try {
      // Ids from earlier builds (lib/legacy-screens) open their new home. A URL fragment
      // names a card on the screen (the menu bar's "Set up Test my Mac…", Guide links).
      const fragment = window.location.hash.replace(/^#/, '') || null;
      const requested = resolveTarget(
        new URLSearchParams(window.location.search).get('screen'),
      );
      if (requested)
        return {
          screen: requested.screen,
          section: requested.section ?? fragment,
        };
      const saved = resolveTarget(sessionStorage.getItem('bloom-screen'));
      if (saved) return { screen: saved.screen, section: saved.section };
    } catch {
      /* Private browsing may disable preference storage. */
    }
    return { screen: 'overview', section: null };
  });
  const [screen, setScreen] = useState<Screen>(initial.screen);
  const [section, setSection] = useState<SectionRequest | null>(() =>
    initial.section
      ? { screen: initial.screen, id: initial.section, nonce: 1 }
      : null,
  );
  const positions = useRef<Record<string, number>>({});
  const lastPages = useRef<Record<string, Screen>>({});
  const pendingScroll = useRef<number | null>(null);
  const scrollRoot = useRef<HTMLElement>(null);
  const readScroll = () =>
    mobile ? (scrollRoot.current?.scrollTop ?? 0) : window.scrollY;
  const moveScroll = (top: number) =>
    (mobile ? scrollRoot.current : window)?.scrollTo({
      top,
      behavior: 'instant',
    });
  const tab = parentFor(screen);
  useEffect(() => setSupportContext(screen), [screen]);
  // Anonymous feature counts: one visit per screen shown (lib/feature-counts.ts).
  useEffect(() => countScreen(screen), [screen]);
  // The card asked for, scrolled into view once its screen shows it (it may fold or load).
  useEffect(() => {
    if (!section) return;
    scrollWhenShown(() => document.getElementById(section.id));
  }, [section]);
  function navigate(requested: ScreenTarget) {
    // An old id from a notification, a Guide link or a peer still opens its new home.
    const target = resolveTarget(requested) ?? {
      screen: splitScreenTarget(requested).screen as Screen,
      section: splitScreenTarget(requested).section,
    };
    const next = target.screen;
    positions.current[screen] = readScroll();
    lastPages.current[sectionFor(screen).id] = screen;
    if (target.section)
      setSection((previous) => ({
        screen: next,
        id: target.section!,
        nonce: (previous?.nonce ?? 0) + 1,
      }));
    if (next === screen) {
      pendingScroll.current = null;
      if (!target.section) moveScroll(0);
    } else {
      pendingScroll.current = target.section
        ? 0
        : (positions.current[next] ?? 0);
      setScreen(next);
    }
  }
  // Tab keys of any age (lib/legacy-screens legacyTabs) open the screen they mean now.
  function selectTab(next: string) {
    const destination = legacyScreen(legacyTab(next));
    if (validScreen(destination)) navigate(destination);
  }
  useLayoutEffect(() => {
    if (pendingScroll.current == null) return;
    moveScroll(pendingScroll.current);
    pendingScroll.current = null;
  }, [screen, tab, mobile]);
  useEffect(() => {
    try {
      sessionStorage.setItem('bloom-screen', screen);
    } catch {
      /* Optional preference. */
    }
  }, [screen]);
  return (
    <Context.Provider
      value={{
        mobile,
        screen,
        tab,
        section,
        navigate,
        selectTab,
        scrollRoot,
        visible: (id) => screen === id,
        selectSection: (section) =>
          navigate(
            sectionFor(screen).id === section.id
              ? screen
              : (lastPages.current[section.id] ?? section.pages[0][0]),
          ),
      }}
    >
      {children}
    </Context.Provider>
  );
}

export function AppScreen({
  name,
  children,
  continuation = false,
}: {
  name: Screen;
  children: ReactNode;
  continuation?: boolean;
}) {
  const { mobile, visible } = useAppNavigation();
  const active = visible(name);
  return (
    <div
      className="app-screen"
      id={continuation ? undefined : `screen-${name}`}
      hidden={!visible(name)}
      role={mobile && !continuation ? 'region' : undefined}
      aria-label={
        mobile && !continuation
          ? sectionFor(name).pages.find(([id]) => id === name)?.[1]
          : undefined
      }
    >
      <ScreenActivity.Provider value={active}>
        <ScreenErrorBoundary name={name}>
          <RetainedContent active={active}>{children}</RetainedContent>
        </ScreenErrorBoundary>
      </ScreenActivity.Provider>
    </div>
  );
}
// Keep local filters/loaded results, without redrawing offscreen charts for
// every one-second snapshot. The first hide still delivers paused props.
const RetainedContent = memo(
  function RetainedContent({
    children,
  }: {
    active: boolean;
    children: ReactNode;
  }) {
    return children;
  },
  (previous, next) => !previous.active && !next.active,
);

export function AppFrame({ children }: { children: ReactNode }) {
  const { mobile } = useAppNavigation();
  const frame = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    if (mobile && frame.current) return bindMobileViewport(frame.current);
  }, [mobile]);
  return (
    <div
      ref={frame}
      className={mobile ? 'app-mobile-frame' : 'app-desktop-frame'}
    >
      {children}
    </div>
  );
}

export function MobileNavigation() {
  const { mobile, screen, navigate } = useAppNavigation();
  const subnav = useRef<HTMLElement>(null);
  useLayoutEffect(() => {
    const nav = subnav.current;
    const header = nav
      ?.closest('.dashboard')
      ?.querySelector<HTMLElement>('.topbar');
    // Wider windows keep the header and both tab bars in one sticky block (globals.css).
    const chrome = nav?.closest<HTMLElement>('.app-chrome');
    if (!nav || !header || (!mobile && !chrome)) return;
    const style = document.documentElement.style;
    const measure = () => {
      if (!mobile) {
        // How far "scroll to this card" stops below the bars (scroll-padding-top).
        style.setProperty(
          '--app-chrome-height',
          `${chrome!.getBoundingClientRect().height}px`,
        );
        return;
      }
      const height = header.getBoundingClientRect().height;
      style.setProperty('--app-header-height', `${height}px`);
      style.setProperty(
        '--app-chrome-height',
        `${height + nav.getBoundingClientRect().height + 14}px`,
      );
    };
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(header);
    observer.observe(nav);
    if (!mobile) observer.observe(chrome!);
    return () => {
      observer.disconnect();
      style.removeProperty('--app-header-height');
      style.removeProperty('--app-chrome-height');
    };
  }, [mobile]);
  useLayoutEffect(() => {
    const nav = subnav.current;
    const selected = nav?.querySelector<HTMLElement>('[aria-current="page"]');
    if (!mobile || !nav || !selected) return;
    // Move only the horizontal menu. scrollIntoView would also move the page,
    // undoing the saved position when returning to a screen.
    const left = selected.offsetLeft;
    const right = left + selected.offsetWidth;
    if (left < nav.scrollLeft) nav.scrollLeft = left;
    else if (right > nav.scrollLeft + nav.clientWidth)
      nav.scrollLeft = right - nav.clientWidth;
  }, [mobile, screen]);
  const current = sectionFor(screen);
  const pages = primaryPages(screen, useViewMode());
  // The More hub has no sub-tabs and no "← More": nothing to show (beta 56).
  const empty = !pages.length && screen === 'tools';
  return (
    <nav
      ref={subnav}
      className={`app-subnav ${mobile ? '' : 'desktop-subnav'} ${empty ? 'app-subnav-empty' : ''}`}
      aria-label={`${current.label} sections`}
    >
      {!pages.some(([id]) => id === screen) && screen !== 'tools' && (
        <>
          <button type="button" onClick={() => navigate('tools')}>
            ← More
          </button>
          {/* The page's name beside it (pass 3): the header says only "More". */}
          <span className="app-subnav-here" aria-current="page">
            {current.pages.find(([id]) => id === screen)?.[1]}
          </span>
        </>
      )}
      {pages.map(([id, label]) => (
        <button
          type="button"
          key={id}
          aria-current={screen === id ? 'page' : undefined}
          aria-controls={`screen-${id}`}
          onClick={() => navigate(id)}
        >
          {label}
        </button>
      ))}
    </nav>
  );
}

export function MobileBottomNavigation() {
  const { mobile, screen, selectSection } = useAppNavigation();
  if (!mobile) return null;
  const current = sectionFor(screen);
  return (
    <nav className="app-bottom-nav" aria-label="Main navigation">
      {appSections.map((section) => {
        const Icon = section.icon;
        return (
          <button
            type="button"
            key={section.id}
            aria-current={section.id === current.id ? 'page' : undefined}
            onClick={() => selectSection(section)}
          >
            <Icon size={21} aria-hidden="true" />
            <span>{section.label}</span>
          </button>
        );
      })}
    </nav>
  );
}

export function MobilePageTitle() {
  const { mobile, screen } = useAppNavigation();
  return mobile ? (
    <span className="app-page-title">{sectionFor(screen).label}</span>
  ) : null;
}

export function DesktopNavigation() {
  const { mobile, screen, selectSection } = useAppNavigation();
  if (mobile) return null;
  return (
    <nav className="desktop-primary-nav" aria-label="Main navigation">
      {appSections.map((section) => {
        const Icon = section.icon;
        return (
          <button
            key={section.id}
            type="button"
            aria-current={
              sectionFor(screen).id === section.id ? 'page' : undefined
            }
            onClick={() => selectSection(section)}
          >
            <Icon size={19} />
            {section.label}
          </button>
        );
      })}
    </nav>
  );
}

// The Tour row opens its sheet instead of a screen (1.61.2). Add another Mac left More in the Oct 30
// pass: Earnings › All Macs has it.
const tourRow = 'tour';
type HubScreen = Screen | typeof tourRow;
type HubRow = [HubScreen, string, string];

/** The More hub (TRIM-UI "LOCKED NAV MAP", beta 56): one row per More screen, Add another
 * Mac, and one closed Advanced row holding the rarely opened screens. */
export function NavigationHub() {
  const { navigate } = useAppNavigation();
  const rows: HubRow[] = [
    ['this-mac', 'This Mac', 'Darkbloom on this Mac, hardware and energy.'],
    [
      'why',
      'Why not earning?',
      'Each link Darkbloom checks before it pays, and what BloomGauge did.',
    ],
    ['help', 'Help', 'Report a problem, troubleshooting, the Guide and About.'],
    [tourRow, tourText.title, tourText.rowDetail],
    ['settings', 'Settings', 'Phone access, appearance, layout and privacy.'],
  ];
  const advanced: HubRow[] = [
    ['diagnostics', 'Diagnostics', 'The Manager’s log, memory and cache.'],
    ['processes', 'Processes', 'CPU, GPU and memory by process.'],
    ['sources', 'Sources', 'Freshness and connection health.'],
  ];
  // 1.62 polish: one card of rows (→ opens the screen), Advanced folded as its last row.
  const card = ([id, title, detail]: HubRow) =>
    id === tourRow ? (
      <TourHubRow key={id} />
    ) : (
      <NavRow
        key={id}
        label={title}
        line={detail}
        onClick={() => navigate(id as Screen)}
      />
    );
  const shown = (row: HubRow) =>
    row[0] === tourRow || hasScreen(row[0]);
  return (
    <section className="navigation-hub" aria-label="More">
      <div className="panel navigation-rows">
        <StdRows>
          {rows.filter(shown).map(card)}
          <FoldRow
            className="navigation-advanced"
            label="Advanced"
            line="Diagnostics, processes and sources."
            onToggle={(open) => {
              // Anonymous feature counts: the Advanced row opened (screen.more.advanced).
              if (open) countFeature('screen.more.advanced');
            }}
          >
            <StdRows>{advanced.filter(shown).map(card)}</StdRows>
          </FoldRow>
        </StdRows>
      </div>
    </section>
  );
}

export function ScreenActivityBoundary({
  active,
  children,
}: {
  active: boolean;
  children: ReactNode;
}) {
  const parent = useScreenActive();
  return (
    <ScreenActivity.Provider value={parent && active}>
      {children}
    </ScreenActivity.Provider>
  );
}
