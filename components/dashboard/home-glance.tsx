'use client';
// The Earnings home's glance (1.63): "is my Mac OK" in one banner, what the account holds, the
// last hour, and one row per Mac. Same data and words as My Macs and the console: the fleet
// reading (lib/my-macs.ts), the account totals and the daily earnings. Nothing is saved or counted.
import { useEffect, useState } from 'react';
import { useAppNavigation, screenAvailable } from './app-navigation';
import { age, money, num, shortModel } from './shared';
import { InfoTip } from './info-tip';
import { tinyWave, tinyWaveChip, tinyWaveTip } from '@/lib/tiny-jobs';
import { paceCents, type EarningsPulseData } from '@/lib/earnings-pulse';
import {
  dailyBounds,
  validDailyEarnings,
  type DailyEarnings,
} from '@/lib/daily-earnings';
import {
  creditsInLastHour,
  glanceBanner,
  tableBanner,
  lastPaidText,
  validGlanceFleet,
  type GlanceFleet,
} from '@/lib/home-glance';
import { macModels, stateText } from '@/lib/my-macs';
import { usePageVisible } from '@/lib/use-page-visibility';
import { useLiveStatus } from './use-live-status';
import { VerdictLine } from './verdict-line';
import { setViewMode, useViewMode } from '@/lib/view-mode-store';

type Account =
  | {
      balance?: number | null;
      lifetime?: number | null;
      count?: number | null;
    }
  | null
  | undefined;

function useFleetHour(active: boolean) {
  const [fleet, setFleet] = useState<GlanceFleet | null>(null);
  const visible = usePageVisible();
  useEffect(() => {
    if (!active || !visible) return;
    const controller = new AbortController();
    const load = async () => {
      try {
        const res = await fetch('/api/machines?hours=1&view=summary', {
          cache: 'no-store',
          signal: AbortSignal.any([
            controller.signal,
            AbortSignal.timeout(10000),
          ]),
        });
        const value: unknown = res.ok ? await res.json() : null;
        if (validGlanceFleet(value)) setFleet(value);
      } catch {
        /* The rows keep the last reading; the banner says "Reading your Macs" before one. */
      }
    };
    void load();
    const timer = setInterval(() => void load(), 10000);
    return () => {
      controller.abort();
      clearInterval(timer);
    };
  }, [active, visible]);
  return fleet;
}

/** This week's local calendar days: today, and the seven days with today. */
function useWeek(active: boolean) {
  const [week, setWeek] = useState<DailyEarnings | null>(null);
  const visible = usePageVisible();
  useEffect(() => {
    if (!active || !visible) return;
    const controller = new AbortController();
    const load = async () => {
      const { start, end } = dailyBounds({ preset: '7d' });
      const params = new URLSearchParams({
        from: String(start),
        to: String(end),
        timezone: Intl.DateTimeFormat().resolvedOptions().timeZone,
      });
      try {
        const res = await fetch('/api/earnings-daily?' + params, {
          cache: 'no-store',
          signal: AbortSignal.any([
            controller.signal,
            AbortSignal.timeout(15000),
          ]),
        });
        const value: unknown = res.ok ? await res.json() : null;
        if (validDailyEarnings(value)) setWeek(value);
      } catch {
        /* Tiles show — until the next minute's read. */
      }
    };
    void load();
    const timer = setInterval(() => void load(), 60000);
    return () => {
      controller.abort();
      clearInterval(timer);
    };
  }, [active, visible]);
  return week;
}

/** One of the four totals in the glance's one row (Andrew, Oct 20: option B). A phone shows
 * the short label so four fit across. */
function Total({
  label,
  short,
  value,
  title,
}: {
  label: string;
  short?: string;
  value: string;
  title?: string;
}) {
  return (
    <div className="glance-total" title={title}>
      <span className="glance-k">
        <span className={short ? 'glance-k-full' : undefined}>{label}</span>
        {short && <span className="glance-k-short">{short}</span>}
      </span>
      <strong>{value}</strong>
    </div>
  );
}

export function HomeGlance({
  account,
  pulse,
  now,
  active,
  settingUp = false,
  serving = null,
  at,
}: {
  account: Account;
  pulse: EarningsPulseData | null | undefined;
  now: number;
  active: boolean;
  /** Darkbloom's setup card shows above: a new Mac, not a stopped one. */
  settingUp?: boolean;
  /** provider.servingNow and its clock: the one live status (lib/live-status) says it in the
   * neutral banner, with its explanation on hover. */
  serving?: unknown;
  at?: number;
}) {
  const { navigate } = useAppNavigation();
  const mode = useViewMode();
  const fleet = useFleetHour(active);
  const week = useWeek(active);
  const macs = fleet?.machines ?? [];
  // A fleet of more than a dozen comes as counts, not rows (native/machines.py `summary`).
  const count = fleet?.table ? (fleet.total ?? 0) : macs.length;
  const status = useLiveStatus({ active, serving, at });
  // One Mac: its status is the banner's neutral line. Several: only a running request is said.
  const said =
    status.key === 'checking' || status.key === 'serving'
      ? null
      : count <= 1 ||
          status.key === 'working' ||
          status.key === 'long' ||
          status.key === 'stuck'
        ? status
        : null;
  const banner = settingUp
    ? {
        tone: 'neutral' as const,
        title: 'Setting up',
        detail: 'Finish the steps above.',
      }
    : fleet?.table
      ? tableBanner(fleet, said?.label ?? null)
      : glanceBanner(macs, said?.label ?? null);
  const today = week?.days.find((d) => d.status === 'today');
  // A week with no covered day reads "—", never $0.00 (the hero's rule).
  const weekUsd = week?.days.some((d) => d.covered)
    ? week.days.reduce(
        (sum, d) => sum + (Number.isFinite(d.usd) ? d.usd : 0),
        0,
      )
    : null;
  const hour = pulse?.windows?.['3600'];
  const hourUsd =
    fleet?.knownInferenceUsd ?? (hour ? hour.microUsd / 1e6 : null);
  // The job count and last paid job come from this Mac's pulse; with more Macs they would
  // be one Mac's, so they show for a single Mac only. The hour window counts the whole hour; the
  // pulse's events only hold the last two minutes (an older collector sends no job count).
  const single = macs.length === 1;
  const counted = typeof hour?.jobs === 'number';
  const times = counted
    ? typeof hour?.lastAt === 'number'
      ? [hour.lastAt]
      : []
    : (pulse?.events ?? []).map((event) => event.at);
  const jobs = counted ? (hour?.jobs ?? 0) : creditsInLastHour(times, now);
  // Tiny requests (1-token calls that pay almost nothing) as a wave: said once, and counted apart.
  const wave = tinyWave(hour);
  const needsLook = banner.tone === 'attention';
  return (
    <section className="home-glance" aria-label="Your Macs at a glance">
      {/* Setting up: the setup card above already says it (Oct 30 pass). */}
      {!settingUp && (
        <div
          className={`glance-status is-${banner.tone}`}
          role="status"
          title={said && banner.title === said.label ? said.explain : undefined}
        >
          <i aria-hidden="true" />
          <span>
            <strong>{banner.title}</strong>
            {banner.detail && ` · ${banner.detail}`}
          </span>
          {needsLook && (
            <button
              type="button"
              className="text-link"
              onClick={() => navigate(screenAvailable('why') ? 'why' : 'now')}
            >
              See why
            </button>
          )}
        </div>
      )}
      {/* Which model to run (Andrew, Oct 30): a card for Manual and Your pick, a line for
          Recommended. */}
      <VerdictLine active={active} />
      <div className="glance-card">
        <div className="glance-totals">
          <Total label="Balance" value={money(account?.balance)} />
          <Total
            label="Earned in total"
            short="Total"
            value={money(account?.lifetime)}
            title={
              account?.count != null ? `${num(account.count)} jobs` : undefined
            }
          />
          <Total label="Today" value={money(today?.usd ?? null)} />
          <Total
            label="Last 7 days"
            short="7 days"
            value={money(weekUsd)}
            title="The 7 local days up to and including today, base rewards included. All Macs · Inference shows a rolling 7 × 24 hours of inference only."
          />
        </div>
        <p className="glance-line">
          <span>
            <strong>Last hour</strong>{' '}
            <span className="glance-money">{money(hourUsd)}</span>
            {single &&
              ` · ${
                jobs
                  ? `${jobs}${!counted && (pulse?.events?.length ?? 0) >= 64 ? '+' : ''} paid ${jobs === 1 ? 'job' : 'jobs'}`
                  : lastPaidText(times, now, age)
              }`}
            {single && wave && (
              <>
                {' '}
                <span className="tiny-chip">{tinyWaveChip(wave)}</span>
                <InfoTip label="About near-zero pay jobs">
                  {tinyWaveTip(wave, money)}
                </InfoTip>
              </>
            )}
            {single && jobs > 0 && ` · ${lastPaidText(times, now, age)}`}
          </span>
        </p>
        {fleet?.table && (
          <p className="footnote">
            {fleet.total} Macs. Each one is in All Macs.
          </p>
        )}
        {/* One Mac: the Pulse card under this says its status, model and ¢/h (Oct 30 pass). */}
        {macs.length > 1 && (
          <ul className="glance-macs" aria-label="Your Macs">
            {macs.map((mac) => {
              const r = mac.report;
              return (
                <li key={mac.installation} className="glance-line">
                  <span>
                    <strong>{mac.name}</strong>
                    {' · '}
                    {stateText(mac.status, mac.report) ?? 'Connecting'}
                    {r?.models.length
                      ? ` · ${macModels(r.models.slice(0, 1), undefined, shortModel)}`
                      : ''}
                  </span>
                  <span className="glance-rate">
                    {r?.ratePerHour == null
                      ? '—'
                      : `${paceCents(r.ratePerHour)}/h`}
                  </span>
                </li>
              );
            })}
          </ul>
        )}
      </div>
      <div className="glance-links">
        <button
          type="button"
          className="text-link"
          onClick={() => navigate('now')}
        >
          Change model or Manager
        </button>
        {mode === 'simple' && (
          <button
            type="button"
            className="text-link"
            onClick={() => setViewMode('full')}
          >
            Switch to Full
          </button>
        )}
      </div>
    </section>
  );
}

/** A money total: two decimals, "<$0.01" for a sub-cent amount, "—" when unknown (Earnings
 * detail's counts). */
export function totalUsd(n: number | null | undefined): string {
  if (n == null || !Number.isFinite(n)) return '—';
  if (n !== 0 && Math.abs(n) < 0.005) return n > 0 ? '<$0.01' : '−<$0.01';
  return money(n, 2);
}
