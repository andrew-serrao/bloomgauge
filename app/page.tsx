'use client';
import { useEffect, useMemo, useRef, useState } from 'react';
import { startChartPolling } from '@/lib/chart-polling';
import { usePageVisible } from '@/lib/use-page-visibility';
import { dashboardConnection, readStatusJSON } from '@/lib/connection-status';
import { BloomStatus } from '@/components/dashboard/bloom-status';
import { PhoneSetupButton } from '@/components/dashboard/phone-setup';
import { useApplySavedTheme } from '@/components/dashboard/theme-toggle';
import { ScreenErrorBoundary } from '@/components/dashboard/screen-error';
import { observeSupportCondition } from '@/lib/support-issues';
import { earningsNoticeText, earningsReportable } from '@/lib/earnings-feed';
import { WorthRunningCard } from '@/components/dashboard/worth-running';
import {
  AppNavigationProvider,
  DesktopNavigation,
  NavigationHub,
  AppScreen,
  MobileNavigation,
  MobileBottomNavigation,
  AppFrame,
  MobilePageTitle,
  useAppNavigation,
  useRequestedSection,
} from '@/components/dashboard/app-navigation';
import { PullToRefresh } from '@/components/dashboard/pull-to-refresh';
import { BloomMark } from '@/components/dashboard/bloom-mark';
import { scrollWhenShown } from '@/lib/scroll-when-shown';
import { CircleDollarSign, Database, Radio, Zap } from 'lucide-react';
import { DemandGlance } from '@/components/dashboard/demand-glance';
import { Tabs, TabsContent } from '@/components/ui/tabs';
import {
  CreditsPanel,
  DEFAULT_EARNINGS_VIEW,
  EarningsPanel,
  HardwareCard,
  ProcessPanel,
  type Hardware,
  type Monitor,
} from '@/components/dashboard/widgets';
import { OptimizerTab } from '@/components/dashboard/optimizer-tab';
import { SettingsScreen } from '@/components/dashboard/settings-screen';
import { HelpScreen } from '@/components/dashboard/help-screen';
import { InfoTip } from '@/components/dashboard/info-tip';
import { TrafficPulse } from '@/components/dashboard/traffic-pulse';
import { NetworkOutageBanner } from '@/components/dashboard/network-outage';
import { MacOS27Card } from '@/components/dashboard/macos27';
import { AppLocationNotice } from '@/components/dashboard/update-notice';
import { PhoneUpdateNotice } from '@/components/dashboard/phone-update';
import { useSetupCardOnScreen } from '@/components/dashboard/darkbloom-setup';
import { DarkbloomSignIn } from '@/components/dashboard/darkbloom-signin';
import { DarkbloomOff } from '@/components/dashboard/darkbloom-off';
import { loginProblem } from '@/lib/darkbloom-signin';
import { DarkbloomSetupArea } from '@/components/dashboard/getting-ready';
import { DarkbloomScreen } from '@/components/dashboard/darkbloom-remove';
import { DiskWritesCard } from '@/components/dashboard/disk-writes';
import { SandboxCard } from '@/components/dashboard/sandbox-card';
import { earningsErrorShown, readDarkbloomSetup } from '@/lib/darkbloom-setup';
import { recordedHistory } from '@/lib/history-start';
import { countingText } from '@/lib/glossary';
import {
  GuardianCallout,
  GuardianReliability,
  GuardianWhy,
} from '@/components/dashboard/optional-parts';
import {
  UsageInvitation,
  useDashboardUsage,
} from '@/components/dashboard/usage-sharing';
import { StarPrompt } from '@/components/dashboard/star-prompt';
import { EarnMoreCard } from '@/components/dashboard/earn-more';
import { ReleaseNotesNotice } from '@/components/dashboard/release-notes';
import { WhatsChanged } from '@/components/dashboard/whats-changed';
import { MyMacs } from '@/components/dashboard/my-macs';
import { AddAnotherMacCard } from '@/components/dashboard/add-another-mac';
import { UsageDataAsk } from '@/components/dashboard/feature-counts';
import { ActivitySharingAsk } from '@/components/dashboard/activity-sharing';
import { ReputationPanel } from '@/components/dashboard/reputation';
import {
  EnergyPanel,
  ConcurrencyHistoryPanel,
} from '@/components/dashboard/operating-history';
import {
  ProviderSessionPanel,
  sessionStamp,
  sessionDuration,
  type ProviderSession,
} from '@/components/dashboard/provider-session';
import { WorkloadPanel } from '@/components/dashboard/workload';
import { DemandReach } from '@/components/dashboard/model-research';
import { FoldCard, LazyFold } from '@/components/dashboard/lazy-fold';
import { HomeGlance, totalUsd } from '@/components/dashboard/home-glance';
import { EarningsLayout } from '@/components/dashboard/earnings-layout';
import { OptimizerLivePanel } from '@/components/dashboard/optimizer-live';
import {
  GpuTile,
  PowerHistoryPanel,
  PowerTile,
} from '@/components/dashboard/power-widgets';
import { WhatPaysNow } from '@/components/dashboard/what-pays-now';
import { useViewMode } from '@/lib/view-mode-store';
import { SwitchReadoutStrip } from '@/components/dashboard/switch-readout-strip';
import { EarningsPulse } from '@/components/dashboard/earnings-pulse';
import { LiveLoad } from '@/components/dashboard/live-load';
import { DayOneCard } from '@/components/dashboard/day-one-card';
import { TourSheet, TourWelcomeCard } from '@/components/dashboard/tour';
import { DailyEarningsPanel } from '@/components/dashboard/daily-earnings';
import type { EarningsPulseData } from '@/lib/earnings-pulse';
import type { TrafficPulseData } from '@/lib/traffic-pulse';
import {
  ForecastSummary,
  HourlyOutputChart,
  type Forecast,
} from '@/components/dashboard/forecast';
import {
  age,
  money,
  num,
  RangePicker,
  shortModel,
  type Range,
} from '@/components/dashboard/shared';
type Provider = {
  tracking?: { counting: boolean; detail: string; serving?: boolean };
  online: boolean;
  starting?: boolean;
  active: boolean;
  model: string;
  version: string;
  sessionTokens: number | null;
  sessionJobs: number | null;
  uptime: number | null;
  tokensPerSecond: number | null;
  memoryGB: number | null;
  session: ProviderSession | null;
  /** native/serving_now.py: a request in flight now, validated by lib/serving-now. */
  servingNow?: unknown;
};
type Snapshot = {
  deviceName?: string;
  at: number;
  forecast?: Forecast;
  pulse?: EarningsPulseData;
  traffic?: TrafficPulseData;
  /** native/network_health.py view(): Darkbloom-wide outage, validated by lib/network-health. */
  networkHealth?: unknown;
  /** native/darkbloom_setup.py: the "Finish setting up Darkbloom" card, validated by lib/darkbloom-setup. */
  darkbloomSetup?: unknown;
  hardware: Hardware;
  provider: Provider;
  earnings: {
    status: string;
    error: string | null;
    updatedAt: number | null;
    balance: number | null;
    lifetime: number | null;
    count: number | null;
    revision?: number;
    /** native/collector.py earnings_on_darkbloom: failing on Darkbloom's side. */
    darkbloomSide?: boolean;
  };
  monitor: Monitor;
  sources: {
    name: string;
    status: string;
    detail: string;
    updatedAt: number | null;
  }[];
};
/** A tile added from Edit layout (Balance, Lifetime, Output throughput, Session requests): one
 * stat in its own small card, in the kit's stat style (redesign pass 2: label 12/500, value
 * 22/600, a 12 px line); the detail behind its ⓘ. */
function Metric({
  label,
  value,
  unit,
  detail,
  info,
  icon: Icon,
  tone = '',
}: {
  label: string;
  value: string;
  unit?: string;
  detail?: string;
  info?: string;
  icon: typeof Zap;
  tone?: string;
}) {
  return (
    <article className={`metric ${tone}`}>
      <div className="metric-label">
        <span>
          {label}
          {info && (
            <InfoTip
              label={`About ${label.toLowerCase()}`}
              className="align-start"
            >
              {info}
            </InfoTip>
          )}
        </span>
        <Icon size={18} />
      </div>
      <div className="metric-value">
        {value}
        <span>{unit}</span>
      </div>
      {detail && <p>{detail}</p>}
    </article>
  );
}
/** Hourly output and the forecast, with the session's figures. The live tokens/s chart is
 * TrafficPulse's, above it on Activity (one tokens/s chart, TRIM-UI). */
function ThroughputPanel({
  provider: p,
  paused,
  forecast,
}: {
  provider: Provider | undefined;
  paused: boolean;
  forecast?: Forecast;
}) {
  const [range, setRange] = useState<Range>({ preset: '24h' });
  return (
    <section className="panel performance-panel">
      <div className="panel-heading">
        <div>
          <h2>Output</h2>
        </div>
        <span className="model-tag">
          <span className={`machine-dot ${p?.online ? '' : 'offline'}`} />
          {p?.session?.models.map(shortModel).join(' + ') ||
            (p?.model ? shortModel(p.model) : 'No model loaded')}
        </span>
      </div>
      <div className="chart-toolbar">
        <RangePicker
          value={range}
          onChange={setRange}
          label="Output date range"
        />
      </div>
      <div className="performance-grid">
        <div>
          <HourlyOutputChart
            range={range}
            paused={paused}
            forecast={forecast}
          />
          {(!range.end || range.end >= (forecast?.at ?? 0)) && (
            <ForecastSummary value={forecast} kind="throughput" />
          )}
        </div>
        <div className="session-details">
          <div>
            <span>{p?.session?.label ?? 'Session'} warm runtime</span>
            <strong>{sessionDuration(p?.uptime)}</strong>
            <small>
              {p?.session
                ? `${p.session.performance?.status === 'counting' || p.session.performance?.status === 'partial' ? 'Counting from' : 'Paused · tracked from'} ${sessionStamp(p.session.performance?.since)}`
                : 'Waiting'}
            </small>
          </div>
          <div>
            <span>Model memory</span>
            <strong>{num(p?.memoryGB, 1)} GB</strong>
          </div>
          <div>
            <span>Provider version</span>
            <strong>{p?.version || '—'}</strong>
          </div>
          <p>
            <InfoTip label="About output history">
              History stays on this Mac. BloomGauge keeps recording with its
              window closed, until you quit it. Output follows the provider’s
              roughly three-second counter updates.
            </InfoTip>
          </p>
        </div>
      </div>
    </section>
  );
}
export default function Dashboard() {
  return (
    <AppNavigationProvider>
      <ScreenErrorBoundary name="dashboard">
        <DashboardContent />
      </ScreenErrorBoundary>
    </AppNavigationProvider>
  );
}
function DashboardContent() {
  const navigation = useAppNavigation();
  const viewMode = useViewMode();
  const pageVisible = usePageVisible();
  // The saved Appearance, applied again once loaded (the top bar's theme button did this).
  useApplySavedTheme();
  const [clock, setClock] = useState(() => Date.now() / 1000);
  useEffect(() => {
    if (!pageVisible) return;
    const timer = setInterval(() => setClock(Date.now() / 1000), 1000);
    return () => clearInterval(timer);
  }, [pageVisible]);
  const { tab, mobile, visible } = navigation;
  // Earnings detail's one segmented control (redesign pass 2, spec §4): Chart · Days · Credits.
  // A link to #credits (the old Credits screen, beta 56) opens Credits.
  const [earningsView, setEarningsView] = useState(DEFAULT_EARNINGS_VIEW);
  const [chartsView, setChartsView] = useState<'charts' | 'days' | 'list'>(
    'charts',
  );
  const creditsAsked = useRequestedSection('credits');
  useEffect(() => {
    if (creditsAsked) setChartsView('list');
  }, [creditsAsked]);
  // The Reliability card is last on Overview, so a link to it (Why not earning?'s "See
  // Reliability", the old Target and Reliability ids) scrolls to the card (beta 56).
  const reliabilityAsked = useRequestedSection('overview-reliability');
  useEffect(() => {
    if (!reliabilityAsked) return;
    // The card shows once its reading arrives, later than the navigation's own look: keep
    // looking for up to 15 s, and never scroll once the person has scrolled or tapped.
    let touched = false;
    const touch = () => {
      touched = true;
    };
    const inputs = ['wheel', 'touchstart', 'keydown', 'pointerdown'];
    for (const name of inputs)
      window.addEventListener(name, touch, { passive: true });
    scrollWhenShown(
      () => document.getElementById('overview-reliability'),
      undefined,
      { tries: 100, delayMs: 150, cancelled: () => touched },
    );
    return () => {
      touched = true;
      for (const name of inputs) window.removeEventListener(name, touch);
    };
  }, [reliabilityAsked]);
  const visited = useRef(new Set(['mac']));
  visited.current.add(tab);
  const [data, setData] = useState<Snapshot | null>(null),
    [error, setError] = useState(''),
    [paused, setPaused] = useState(false);
  // Hourly history is ~100 KB and changes a few times a minute; the server
  // leaves it out when this revision is current.
  const knownHours = useRef<{
    revision: string;
    hours: Monitor['hours'];
  } | null>(null);
  // Live numbers need one-second readings only on the Mac tab.
  const liveTab = tab === 'mac';
  useEffect(() => {
    if (paused || !pageVisible) return;
    return startChartPolling({
      issueContext: 'overview',
      load: async (signal) => {
        const read = async (known: typeof knownHours.current) =>
          (await readStatusJSON(
            await fetch(
              known
                ? `/api/snapshot?hours=${encodeURIComponent(known.revision)}`
                : '/api/snapshot',
              { signal, cache: 'no-store' },
            ),
            'Dashboard connection',
          )) as Snapshot;
        const known = knownHours.current;
        let d = await read(known);
        if (d?.monitor && !Array.isArray(d.monitor.hours)) {
          // Omitted only for the revision we sent; anything else, ask for the full reading.
          if (known && d.monitor.hoursRevision === known.revision)
            d.monitor.hours = known.hours;
          else d = await read(null);
        }
        if (d?.monitor && Array.isArray(d.monitor.hours)) {
          knownHours.current = d.monitor.hoursRevision
            ? { revision: d.monitor.hoursRevision, hours: d.monitor.hours }
            : null;
        }
        if (
          !d ||
          !Number.isFinite(d.at) ||
          !d.hardware ||
          !d.provider ||
          !d.earnings ||
          !d.monitor ||
          !Array.isArray(d.sources) ||
          d.sources.some(
            (source) =>
              !source ||
              typeof source.name !== 'string' ||
              typeof source.detail !== 'string',
          )
        )
          throw Error('The local snapshot is not ready.');
        return d;
      },
      onValue: (d) => {
        // Darkbloom's own outage is no BloomGauge problem: the notice says so instead.
        observeSupportCondition(
          'connection',
          'earnings',
          earningsReportable(d.earnings),
        );
        setData((previous) => ({
          ...d,
          forecast:
            previous?.forecast?.at === d.forecast?.at
              ? previous?.forecast
              : d.forecast,
          monitor:
            previous?.monitor.updatedAt === d.monitor.updatedAt &&
            previous.monitor.revision === d.monitor.revision &&
            previous.monitor.observedAt === d.monitor.observedAt &&
            previous.monitor.status === d.monitor.status
              ? previous.monitor
              : d.monitor,
          earnings:
            previous?.earnings.updatedAt === d.earnings.updatedAt &&
            previous.earnings.status === d.earnings.status &&
            previous.earnings.revision === d.earnings.revision &&
            previous.earnings.error === d.earnings.error &&
            previous.earnings.darkbloomSide === d.earnings.darkbloomSide
              ? previous.earnings
              : d.earnings,
        }));
        setError('');
      },
      onError: (error) =>
        setError(
          error instanceof TypeError
            ? 'The dashboard connection is unavailable. Retrying automatically.'
            : error.message,
        ),
      intervalMs: liveTab ? 1000 : 5000,
      timeoutMs: 10000,
    });
  }, [paused, pageVisible, liveTab]);
  useEffect(() => {
    if (paused || !pageVisible)
      observeSupportCondition('connection', 'earnings', false);
    return () => observeSupportCondition('connection', 'earnings', false);
  }, [paused, pageVisible]);
  const h = data?.hardware,
    p = data?.provider,
    e = data?.earnings;
  // Analysis › Activity's models: the session's set, else the model loaded.
  const activityModels = p?.session?.models.length
    ? p.session.models
    : p?.model
      ? [p.model]
      : [];
  // The hourly ledger's start and how far back Darkbloom's newest 1,000 jobs reach: why a
  // new install's earnings charts are short (lib/history-start).
  const monitor = data?.monitor;
  const ledger = useMemo(
    () =>
      recordedHistory(
        monitor?.hours,
        monitor?.coverageStartedAt,
        monitor?.observedAt ?? monitor?.updatedAt,
      ),
    [
      monitor?.hours,
      monitor?.coverageStartedAt,
      monitor?.observedAt,
      monitor?.updatedAt,
    ],
  );
  const darkbloomSetup = readDarkbloomSetup(data?.darkbloomSetup);
  // A new Mac's missing login is said once: by the setup card on screen, not again here.
  const setupCard = useSetupCardOnScreen();
  // While Darkbloom is being set up, the setup card and the tour card are the whole home. A
  // checklist that is hidden (a Mac that only views another) leaves the normal home.
  const settingUp =
    setupCard.card !== null || (setupCard.pending && !!darkbloomSetup?.show);
  const earningsNotice = earningsErrorShown(
    e?.error,
    setupCard,
    !!darkbloomSetup?.show,
  );
  const now = paused && data ? data.at : clock;
  const connection = dashboardConnection(
    data?.at,
    now,
    error,
    paused,
    pageVisible,
  );
  const { stale, live } = connection;
  // A single missed refresh need not blank still-fresh charts. Control guards
  // continue using their own fresh responses and the unmodified error state.
  const readingsFresh = dashboardConnection(
    data?.at,
    now,
    '',
    false,
    true,
  ).live;
  // Live readings say this Mac is earning: provider online, earnings confirmed and recent.
  const earning =
    live &&
    p?.online === true &&
    e?.status === 'ok' &&
    !e.error &&
    e.updatedAt != null &&
    now - e.updatedAt >= 0 &&
    now - e.updatedAt <= 60;
  useDashboardUsage(pageVisible && !!data);
  return (
    <AppFrame>
      <main
        ref={navigation.scrollRoot}
        className={`dashboard${mobile ? ' mobile-app' : ''}`}
      >
        {/* Header and tab bars, kept on screen while the page scrolls (globals.css). */}
        <div className="app-chrome">
          <header className="topbar">
            <div className="brand">
              <span className="brand-icon">
                <BloomMark size={42} />
              </span>
              <div>
                <strong>
                  BloomGauge
                  <MobilePageTitle />
                </strong>
                {data?.deviceName && <p>{data.deviceName}</p>}
              </div>
            </div>
            {/* 1.62 polish: Pause live view is in the status panel, and Appearance only in
                More → Settings (the top bar clipped at 390 px). */}
            <div className="header-actions">
              <PhoneSetupButton />
              <BloomStatus
                data={data}
                now={clock}
                error={error}
                paused={paused}
                visible={pageVisible}
                onPausedChange={setPaused}
              />
            </div>
          </header>
          <DesktopNavigation />
          <MobileNavigation />
        </div>
        {/* On Overview the Mac's name sits in the hero's header (TRIM-UI review). */}
        {/* Not on My Macs and All Macs (every Mac), nor More's hub, Settings and Help (the
            app's, not this Mac's numbers; 1.62 polish). */}
        {!['machines', 'overview', 'tools', 'settings', 'help'].includes(
          navigation.screen,
        ) && (
          <div className="device-scope" aria-label="Current Mac">
            {/* Network is the whole network's numbers, not this Mac's. The tab strip already
                leads home, so no "My Macs" link here (1.62 polish). */}
            <span>
              {navigation.screen === 'network'
                ? 'Darkbloom network'
                : `${data?.deviceName || 'This Mac'}${h?.chip ? ` · ${h.chip}` : ''}`}
            </span>
          </div>
        )}
        {/* The What's new list when something opens it; the banner itself sits under the
            hero on Overview (nothing above the hero but problem notices). */}
        <ReleaseNotesNotice banner={false} />
        <Tabs
          value={tab}
          onValueChange={(v) => navigation.selectTab(String(v))}
          className="dashboard-tabs"
        >
          <TabsContent
            value="mac"
            className={`mac-overview ${navigation.screen === 'overview' ? 'is-overview' : ''}`}
            keepMounted
          >
            {e?.error && earningsNotice && !loginProblem(e.error) && (
              <div role="status" className="notice">
                Earnings: {earningsNoticeText(e)}{' '}
                {e.updatedAt ? 'Last confirmed values remain visible.' : ''}
              </div>
            )}
            {/* A missing or expired Darkbloom login: Sign in to Darkbloom on the Mac (the
                phone says where), and the sign-in itself while it runs. */}
            <DarkbloomSignIn
              error={earningsNotice ? e?.error : null}
              confirmed={!!e?.updatedAt}
            />
            {/* Darkbloom stopped (a stop of yours, its Pause, or a stop that outlived a reboot):
                one Start, no Terminal (Nov 6). */}
            <DarkbloomOff active={pageVisible} />
            <AppScreen name="tools">
              <NavigationHub />
            </AppScreen>
            <div className="desktop-earnings-workspace earnings-workspace-layout">
              <AppScreen name="overview">
                <DarkbloomSetupArea
                  setup={darkbloomSetup}
                  memoryGB={h?.memoryTotalGB}
                  active={
                    visible('overview') &&
                    tab === 'mac' &&
                    pageVisible &&
                    !paused
                  }
                />
                <NetworkOutageBanner health={data?.networkHealth} />
                <AppLocationNotice />
                {/* On the phone: an update waiting on this Mac, with Install now (beta 57). */}
                <PhoneUpdateNotice
                  active={navigation.screen === 'overview' && !paused}
                />
                {GuardianCallout && (
                  <GuardianCallout
                    paused={paused}
                    serving={readingsFresh ? p?.servingNow : null}
                  />
                )}
                {/* Darkbloom 0.9.18: "Update to macOS 27 to get base rewards again.", weekly,
                    when BASE_REWARD_NOTICE_27 is on and BK Guardian says so (lib/macos27.ts). */}
                <MacOS27Card
                  active={navigation.screen === 'overview' && !paused}
                />
                {/* 1.61: one line while a model switch runs or the model is not ready. */}
                <SwitchReadoutStrip />
                {/* 1.62 polish: the update's What's changed card here too, where people land,
                    as on Control → Now. Got it in either place closes both. */}
                <WhatsChanged />
                {/* The tour's welcome card, until it is used or put off. */}
                <TourWelcomeCard
                  active={navigation.screen === 'overview' && !paused}
                  waiting={setupCard.card !== null}
                />
                {/* 1.63: the glance (is my Mac OK, the last hour, one row per Mac). Simple
                    stops here; Full keeps the Overview's cards below it. */}
                <HomeGlance
                  account={e}
                  pulse={data?.pulse}
                  now={now}
                  active={navigation.screen === 'overview' && !paused}
                  settingUp={!!darkbloomSetup?.show}
                  serving={readingsFresh ? p?.servingNow : null}
                  at={data?.at}
                />
                {/* The Overview's cards, on desktop and phone. */}
                {viewMode === 'full' && (
                  <EarningsLayout
                    // Nothing withdrawn yet: Balance takes the row, Lifetime says nothing.
                    fold={
                      e?.lifetime != null && e.lifetime === e.balance
                        ? { hide: 'lifetime', into: 'balance' }
                        : null
                    }
                    // Your earning days sits under the Pulse's bars (1.64, Andrew Oct 23).
                    embed={{ card: 'daily', into: 'pulse' }}
                    render={(id, shown, embedded) => {
                      switch (id) {
                        case 'balance':
                          return (
                            <Metric
                              label="Balance"
                              value={money(e?.balance)}
                              info={`Confirmed by Darkbloom, synced every 20 s · ${age(e?.updatedAt, now)}.${e?.lifetime != null && e.lifetime === e.balance ? ` Lifetime is the same: nothing withdrawn yet · ${num(e?.count)} credits.` : ''}`}
                              icon={CircleDollarSign}
                              tone="money"
                            />
                          );
                        case 'lifetime':
                          // Nothing withdrawn yet: one tile says it all (the Balance tile's ⓘ).
                          if (e?.lifetime != null && e.lifetime === e.balance)
                            return null;
                          return (
                            <Metric
                              label="Lifetime"
                              value={money(e?.lifetime)}
                              info={`Account total · ${num(e?.count)} credited entries.`}
                              icon={Database}
                            />
                          );
                        case 'throughput':
                          return (
                            <Metric
                              label="Output throughput"
                              value={num(
                                p?.tokensPerSecond == null
                                  ? null
                                  : p.tokensPerSecond * 3600,
                              )}
                              unit="tokens/hour"
                              detail={
                                p?.tracking?.counting
                                  ? 'Warm model counter change · ~3s source sample'
                                  : (p?.tracking?.detail ??
                                    'Waiting for a fresh provider snapshot')
                              }
                              icon={Zap}
                              tone="compute"
                            />
                          );
                        case 'requests':
                          return (
                            <Metric
                              label={`${p?.session?.label ?? 'Session'} warm requests`}
                              value={`${p?.session?.performance?.requestsPartial && p.sessionJobs != null ? '≥ ' : ''}${num(p?.sessionJobs)}`}
                              detail={`${p?.session?.performance?.tokensPartial && p.sessionTokens != null ? '≥ ' : ''}${num(p?.sessionTokens)} warm output tokens · ${p?.session?.performance?.requestsPartial || p?.session?.performance?.tokensPartial ? 'partial counter coverage · ' : ''}${p?.session?.performance?.status === 'counting' || p?.session?.performance?.status === 'partial' ? `counted from ${sessionStamp(p.session.performance.since)}` : 'statistics paused'}`}
                              icon={Radio}
                            />
                          );
                        case 'pulse':
                          // The What's new banner sits right under the hero (TRIM-UI review).
                          // No first-week card since the 1.62 polish: Full only, gone by day 9.
                          return (
                            <>
                              <EarningsPulse
                                session={p?.session}
                                tracking={p?.tracking}
                                pulse={data?.pulse}
                                monitor={data?.monitor}
                                paused={paused}
                                active={
                                  shown && visible('overview') && tab === 'mac'
                                }
                                connected={(paused || readingsFresh) && !!data}
                                outlookConnected={(paused || !stale) && !!data}
                                forecast={data?.forecast}
                                earningsUpdatedAt={e?.updatedAt}
                                earningsStatus={e?.status}
                                at={data?.at}
                                serving={p?.servingNow}
                                traffic={data?.traffic}
                                settingUp={!!darkbloomSetup?.show}
                                device={`${data?.deviceName || 'This Mac'}${h?.chip ? ` · ${h.chip}` : ''}`}
                                extra={
                                  embedded ? (
                                    <DailyEarningsPanel
                                      embedded
                                      paused={paused}
                                      projection={data?.forecast?.modelProjection}
                                      connected={(paused || !stale) && !!data}
                                      ledger={ledger}
                                      lifetimeJobs={e?.count}
                                    />
                                  ) : undefined
                                }
                              />
                              {/* Live CPU, GPU and power under the pulse meter (Andrew, Oct 20). */}
                              <LiveLoad
                                hardware={h}
                                snapshotAt={data?.at}
                                connected={(paused || readingsFresh) && !!data}
                                model={p?.model}
                                paused={paused}
                              />
                              {/* Days 1 to 8: what Macs like this one are paid (lib/day-one.ts). */}
                              <DayOneCard
                                active={
                                  shown && visible('overview') && tab === 'mac'
                                }
                                connected={(paused || readingsFresh) && !!data}
                                settingUp={!!darkbloomSetup?.show}
                                now={now}
                              />
                              <ReleaseNotesNotice />
                            </>
                          );
                        case 'optimizer':
                          return (
                            <OptimizerLivePanel
                              active={
                                shown && visible('overview') && tab === 'mac'
                              }
                            />
                          );
                        case 'demand':
                          return <DemandGlance paused={paused} pay />;
                        case 'earnings':
                          return (
                            <EarningsPanel
                              m={data?.monitor}
                              at={Math.floor(data?.at ?? now)}
                              forecast={data?.forecast}
                              ledger={ledger}
                              lifetimeJobs={e?.count}
                            />
                          );
                        case 'daily':
                          if (embedded) return null;
                          return (
                            <DailyEarningsPanel
                              paused={paused}
                              projection={data?.forecast?.modelProjection}
                              connected={(paused || !stale) && !!data}
                              ledger={ledger}
                              lifetimeJobs={e?.count}
                            />
                          );
                        case 'power':
                          return (
                            <PowerTile
                              hardware={h}
                              snapshotAt={data?.at}
                              connected={(paused || readingsFresh) && !!data}
                              paused={paused}
                              now={now}
                            />
                          );
                        case 'gpu':
                          return (
                            <GpuTile
                              hardware={h}
                              connected={(paused || readingsFresh) && !!data}
                              paused={paused}
                            />
                          );
                        case 'powerHistory':
                          return (
                            <PowerHistoryPanel
                              paused={paused}
                              hardware={h}
                              snapshotAt={data?.at}
                              connected={(paused || readingsFresh) && !!data}
                              now={now}
                            />
                          );
                      }
                    }}
                  />
                )}
                {/* Reliability, last on Overview as before beta 55 (Andrew, Oct 6: "put
                    reliability at the bottom of the overview, no point in putting it in its
                    own tab"). On a phone too. */}
                {viewMode === 'full' && GuardianReliability && (
                  <GuardianReliability paused={paused} />
                )}
                <AddAnotherMacCard
                  active={navigation.screen === 'overview' && !paused}
                  earning={earning}
                />
                {/* Detailed usage data's one-time card on an updated Mac (Andrew, Oct 27): right
                    after Earn more in the Mac's line of one-time cards. */}
                <ActivitySharingAsk
                  active={navigation.screen === 'overview' && !paused}
                />
                <UsageInvitation
                  active={
                    navigation.screen === 'overview' && pageVisible && !!data
                  }
                />
                {/* The quiet anonymous usage data ask on an updated Mac: last in the Mac's line
                    of one-time cards (one at a time, lib/overview-cards). */}
                <UsageDataAsk
                  active={navigation.screen === 'overview' && !paused}
                  earning={earning}
                />
                {/* An existing provider's one-time offer after the first earning day: first in
                    the Mac's line of one-time cards (native/earn_more_card.py). The one Manager
                    pitch on the home since the 1.62 polish (the 2-hour suggestion card is gone). */}
                <EarnMoreCard
                  active={navigation.screen === 'overview' && !paused}
                />
                <StarPrompt
                  active={navigation.screen === 'overview' && !paused}
                  earning={earning}
                />
              </AppScreen>
              <AppScreen name="charts">
                {/* Earnings detail (redesign pass 2, spec §4): one segmented control, then
                    the view. Chart: the earnings chart and By model. Days: the earning-days
                    calendar. Credits (#credits): the saved credit list. The totals are the
                    home's Totals card. */}
                <div
                  id="credits"
                  className="app-result-toggle charts-view-toggle"
                  role="group"
                  aria-label="Earnings detail view"
                >
                  <button
                    type="button"
                    aria-pressed={chartsView === 'charts'}
                    onClick={() => setChartsView('charts')}
                  >
                    Chart
                  </button>
                  <button
                    type="button"
                    aria-pressed={chartsView === 'days'}
                    onClick={() => setChartsView('days')}
                  >
                    Days
                  </button>
                  <button
                    type="button"
                    aria-pressed={chartsView === 'list'}
                    onClick={() => setChartsView('list')}
                  >
                    Credits
                  </button>
                </div>
                {chartsView === 'list' ? (
                  <CreditsPanel
                    paused={paused || !visible('charts') || tab !== 'mac'}
                    revision={e?.revision ?? 0}
                  />
                ) : chartsView === 'days' ? (
                  <DailyEarningsPanel
                    paused={paused}
                    projection={data?.forecast?.modelProjection}
                    connected={(paused || !stale) && !!data}
                    ledger={ledger}
                    lifetimeJobs={e?.count}
                  />
                ) : (
                  <EarningsPanel
                    m={data?.monitor}
                    at={Math.floor(data?.at ?? now)}
                    forecast={data?.forecast}
                    ledger={ledger}
                    lifetimeJobs={e?.count}
                    view={earningsView}
                    onView={setEarningsView}
                  />
                )}
              </AppScreen>
            </div>
            {/* More › This Mac: #darkbloom · #hardware · #energy (beta 56). */}
            {/* More › This Mac (redesign pass 2, spec §4): Hardware, Energy, then the Darkbloom
                install with Remove at the bottom. */}
            <AppScreen name="this-mac">
              <section id="hardware" className="screen-section">
                <HardwareCard
                  h={h}
                  paused={paused || !visible('this-mac') || tab !== 'mac'}
                />
              </section>
              <section id="energy" className="screen-section">
                <WorthRunningCard
                  paused={paused || !visible('this-mac') || tab !== 'mac'}
                />
                <EnergyPanel
                  paused={paused || !visible('this-mac') || tab !== 'mac'}
                />
              </section>
              <section id="disk-writes" className="screen-section">
                <DiskWritesCard
                  active={visible('this-mac') && tab === 'mac'}
                />
              </section>
              <section id="sandbox" className="screen-section">
                <SandboxCard active={visible('this-mac') && tab === 'mac'} />
              </section>
              <section id="darkbloom" className="screen-section">
                <DarkbloomScreen
                  active={visible('this-mac') && tab === 'mac'}
                />
              </section>
            </AppScreen>
            {/* Analysis › Activity (redesign pass 2, spec §4): what this Mac is doing now.
                #throughput (Traffic, with Output by hour folded in) · #demand-reach, then four
                closed rows that mount only when opened: #workload, #reputation, #concurrency
                and #sessions. */}
            <AppScreen name="activity">
              <div className="analysis-stack">
                <section id="throughput" className="screen-section">
                  <TrafficPulse
                    traffic={data?.traffic}
                    paused={paused}
                    active={visible('activity') && tab === 'mac' && pageVisible}
                    connected={(paused || readingsFresh) && !!data}
                    forecast={data?.forecast}
                    outputPaused={
                      paused || !visible('activity') || tab !== 'mac'
                    }
                  />
                </section>
                <DemandReach
                  paused={paused || !visible('activity') || tab !== 'mac'}
                  models={activityModels}
                  first={p?.model || activityModels[0] || null}
                />
                <FoldCard label="More about this Mac’s work">
                  <LazyFold
                    id="workload"
                    label="Workload"
                    line="Which requests pay, by size"
                  >
                    <WorkloadPanel
                      paused={paused}
                      enabled={visible('activity') && tab === 'mac'}
                      bare
                    />
                  </LazyFold>
                  <LazyFold
                    id="reputation"
                    label="Reputation"
                    line="How Darkbloom rates this Mac"
                  >
                    <ReputationPanel
                      bare
                      session={p?.session ?? null}
                      paused={paused || !visible('activity') || tab !== 'mac'}
                    />
                  </LazyFold>
                  <LazyFold
                    id="concurrency"
                    label="Requests running together"
                    line="How many requests this Mac runs at once"
                  >
                    <ReputationPanel
                      concurrencyOnly
                      session={p?.session ?? null}
                      paused={paused || !visible('activity') || tab !== 'mac'}
                    />
                    <ConcurrencyHistoryPanel
                      paused={paused || !visible('activity') || tab !== 'mac'}
                    />
                  </LazyFold>
                  <LazyFold
                    id="sessions"
                    label="Sessions"
                    line={
                      [
                        p?.session?.label,
                        activityModels.map(shortModel).join(' + '),
                        p?.version ? `Darkbloom ${p.version}` : '',
                      ]
                        .filter(Boolean)
                        .join(' · ') || 'Provider sessions on this Mac'
                    }
                  >
                    <ProviderSessionPanel
                      session={p?.session ?? null}
                      paused={paused || !visible('activity') || tab !== 'mac'}
                    />
                  </LazyFold>
                </FoldCard>
              </div>
            </AppScreen>
            <div className="bottom-grid">
              <AppScreen name="processes">
                <ProcessPanel h={h} />
              </AppScreen>
            </div>
            {GuardianWhy && (
              <AppScreen name="why">
                <GuardianWhy
                  paused={paused}
                  serving={readingsFresh ? p?.servingNow : null}
                  settingUp={settingUp}
                />
              </AppScreen>
            )}
            {/* More › Help: #feedback (the actions) · #troubleshooting · #guide · #about. */}
            <AppScreen name="help">
              <HelpScreen />
            </AppScreen>
            {/* More › Settings: #phone · appearance, temperature · layout · #privacy. */}
            <AppScreen name="settings">
              <SettingsScreen />
            </AppScreen>
            <AppScreen name="machines">
              <MyMacs paused={paused} />
            </AppScreen>
            <AppScreen name="sources">
              {/* Redesign pass 2: a card with a plain title. */}
              <section className="panel sources" aria-label="Connected sources">
                <div className="panel-heading">
                  <div>
                    <h2>Connected sources</h2>
                  </div>
                  <span className="small muted">
                    Last snapshot {age(data?.at, now)}
                  </span>
                </div>
                <div className="source-grid">
                  {data?.sources.map((s) => (
                    <div key={s.name} className="source">
                      <span
                        className={`source-dot ${s.status === 'ok' ? '' : 'warn'}`}
                      />
                      <div>
                        <strong>{s.name}</strong>
                        <p>{s.detail}</p>
                      </div>
                      <span>
                        {s.status === 'ok'
                          ? 'Connected'
                          : s.status === 'stale'
                            ? 'Stale'
                            : 'Unavailable'}
                      </span>
                    </div>
                  ))}
                </div>
              </section>
            </AppScreen>
          </TabsContent>
          <TabsContent value="optimizer" keepMounted>
            {visited.current.has('optimizer') && (
              <ScreenErrorBoundary name="models">
                <OptimizerTab
                  paused={paused || tab !== 'optimizer'}
                  connectionError={error}
                  pulse={data?.pulse}
                  serving={readingsFresh ? p?.servingNow : null}
                  // Now ¢/h (the pulse's 30-minute window, as My Macs reads it): the one
                  // Idle test on Models screens (lib/glossary macStateFromPace).
                  nowRate={
                    data?.pulse?.status === 'live'
                      ? (data.pulse.windows['1800']?.ratePerHour ?? null)
                      : null
                  }
                />
              </ScreenErrorBoundary>
            )}
          </TabsContent>
        </Tabs>
      </main>
      <PullToRefresh paused={paused} />
      <TourSheet guardian={GuardianWhy !== null} />
      <MobileBottomNavigation />
    </AppFrame>
  );
}
