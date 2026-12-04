'use client';
import { useEffect, useState } from 'react';
import { startChartPolling } from '@/lib/chart-polling';
import { usePageVisible } from '@/lib/use-page-visibility';
import {
  newsLines,
  newsSummary,
  pushText,
  validNetworkNews,
  type NetworkNews as News,
} from '@/lib/network-news';
import { useScreenActive } from './app-navigation';
import { InfoTip } from './info-tip';
import { SourceTag } from './source-tag';
import { FoldRow, StdRows } from './std-rows';
import { useExpectedPay } from './use-expected-pay';

const day = (at: number, now: number) => {
  const date = new Date(at * 1000);
  const today = date.toDateString() === new Date(now * 1000).toDateString();
  return date.toLocaleString(
    [],
    today
      ? { hour: 'numeric', minute: '2-digit' }
      : { weekday: 'short', month: 'short', day: 'numeric' },
  );
};

async function load(signal: AbortSignal): Promise<News> {
  const response = await fetch('/api/network/news', {
    signal,
    cache: 'no-store',
  });
  if (!response.ok) throw new Error('Waiting for the dashboard connection.');
  const value: unknown = await response.json();
  if (!validNetworkNews(value))
    throw new Error('Network news could not be read. Update BloomGauge.');
  return value;
}

/** Watches /api/network/news while the screen shows. */
function useNews() {
  const active = useScreenActive();
  const visible = usePageVisible();
  const [news, setNews] = useState<News | null>(null);
  const [error, setError] = useState('');
  useEffect(() => {
    if (!active || !visible) return;
    return startChartPolling<News>({
      load,
      intervalMs: 60000,
      onValue: (value) => {
        setNews(value);
        setError('');
      },
      onError: (e) => setError(e.message),
    });
  }, [active, visible]);
  return { news, setNews, error, setError };
}

/** Models joining or leaving Darkbloom and big swings in how many Macs serve one (last 30
 * days). Pass 2 (redesign spec §4 Analysis › Network): a one-line info card that opens to the
 * list; the phone notice is a Notifications row in More › Settings (NetworkNewsMute). */
export function NetworkNews({
  offeredNotInCatalog,
  names,
}: {
  offeredNotInCatalog?: readonly string[];
  names?: Record<string, string>;
}) {
  const { news, error } = useNews();
  const [open, setOpen] = useState<boolean | null>(null);
  const now = news?.at ?? Date.now() / 1000;
  const newModels = [
    ...new Set(news?.items.filter((i) => i.kind === 'new').map((i) => i.model) ?? []),
  ];
  const expected = useExpectedPay(newModels);
  const lines = newsLines(news, { offeredNotInCatalog, names, expected });
  // A dropped model this Mac still offers opens the card by itself.
  const flagged = lines.some((l) => l.flag);
  return (
    <section className="panel fold-card network-news" aria-label="Network news">
      <StdRows>
        <FoldRow
          id="network-news"
          label={
            <>
              Network news
              <InfoTip label="About network news" className="align-start">
                From public network data: a new model counts once 3 or more Macs
                serve it for 10 minutes, a swing once the Macs serving a model
                halve or double. ¢/h is an estimate for Macs like yours. “Needs
                machines” is Darkbloom’s own label for a model this Mac offers,
                shown once it has held in 6 of the last 12 hours: a pointer, not
                a promise of pay.
              </InfoTip>
            </>
          }
          line={newsSummary(news, lines, now)}
          open={open ?? flagged}
          onToggle={setOpen}
        >
          {error && (
            <p className="notice" role="status">
              {news ? 'Network news is not live. ' : ''}
              {error}
            </p>
          )}
          {lines.length ? (
            <ol className="manager-evidence-rows network-news-rows">
              {lines.map((line) => (
                <li
                  key={line.key}
                  className={line.flag ? 'flagged' : undefined}
                >
                  <div className="manager-evidence-model">
                    <strong>{line.title}</strong>
                  </div>
                  <div className="manager-evidence-rate">
                    <small>{day(line.at, now)}</small>
                  </div>
                  <small className="manager-evidence-why">
                    {line.facts.join(' · ')}
                    {line.source && (
                      <>
                        {' '}
                        <SourceTag source={line.source} title={line.title} />
                      </>
                    )}
                  </small>
                  {line.flag && (
                    <p className="network-news-flag">{line.flag.text}</p>
                  )}
                </li>
              ))}
            </ol>
          ) : (
            news && (
              <p className="footnote">
                {news.watchingSince != null
                  ? `No changes since ${day(news.watchingSince, now)}.`
                  : 'Starting to watch the network.'}
              </p>
            )
          )}
        </FoldRow>
      </StdRows>
    </section>
  );
}

/** Under Notifications' "New models on the network" row (More › Settings): the phone notice's
 * state and Mute for a week. Its on/off is that row's Phone switch (native/notify_settings.py
 * keeps the two in step), so its old Turn on / Turn off button is gone: one way to do each
 * thing. */
export function NetworkNewsMute() {
  const { news, setNews, error, setError } = useNews();
  const [busy, setBusy] = useState(false);
  async function save(body: object) {
    setBusy(true);
    try {
      const response = await fetch('/api/network/news', {
        method: 'POST',
        cache: 'no-store',
        signal: AbortSignal.timeout(15000),
        headers: {
          'Content-Type': 'application/json',
          'X-Bloom-Action': 'network-news',
        },
        body: JSON.stringify(body),
      });
      const value = (await response.json()) as News['push'] & {
        error?: string;
      };
      if (!response.ok) throw new Error(value.error || 'Could not save this.');
      setNews((n) => (n ? { ...n, push: value } : n));
      setError('');
    } catch (e) {
      setError(
        e instanceof Error && e.name !== 'TimeoutError'
          ? e.message
          : 'The setting could not be confirmed. Try again.',
      );
    } finally {
      setBusy(false);
    }
  }
  const push = news?.push;
  if (!news || !push?.enabled) return null;
  const now = news.at;
  const muted = !!push.mutedUntil && push.mutedUntil > now;
  return (
    <small className="manager-evidence-why network-news-mute">
      {pushText(push, now).replace(/\.$/, '')} ·{' '}
      <button
        type="button"
        className="text-link"
        disabled={busy}
        onClick={() => void save({ action: muted ? 'unmute' : 'mute' })}
      >
        {muted ? 'Unmute' : 'Mute for a week'}
      </button>
      {error && (
        <span className="range-error" role="alert">
          {' '}
          {error}
        </span>
      )}
    </small>
  );
}
