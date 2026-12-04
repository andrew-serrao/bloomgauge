'use client';
import { InfoTip } from './info-tip';
import { useEffect, useRef, useState } from 'react';
import { Button } from '@/components/ui/button';
import { startChartPolling } from '@/lib/chart-polling';
import { usePageVisible } from '@/lib/use-page-visibility';
import {
  TEXT,
  cardShown,
  developmentLine,
  enableBlocker,
  explainText,
  shortExplain,
  graceLabel,
  historyTitle,
  idLine,
  incidentLine,
  nextMisses,
  notLiveLine,
  pauseLine,
  pauseMenu,
  phoneOffLine,
  pollMs,
  problemLine,
  quietSwitchUsable,
  quietText,
  readReply,
  resumeLine,
  statusLine,
  testBlocked,
  testLine,
  type AlarmAction,
  type AlarmView,
  type DayClock,
  type SnoozeChoice,
} from '@/lib/guardian-outside-alarm';
import {
  useAppNavigation,
  useRequestedSection,
  useScreenActive,
} from './app-navigation';
import { FoldRow, NavRow } from './std-rows';
import { OFFLINE_NOTICES_TARGET, privacyRow } from '@/lib/privacy';

const ROUTE = '/api/guardian/alarm';

const clock = (at: number) =>
  new Date(at * 1000).toLocaleTimeString([], {
    hour: 'numeric',
    minute: '2-digit',
  });

// Quiet hours in the same clock as the times above: "10 PM–7 AM" on a 12-hour clock (whole
// hours without ":00"), "22:00–07:00" on a 24-hour one.
const TWELVE_HOUR =
  new Intl.DateTimeFormat([], { hour: 'numeric' }).resolvedOptions().hour12 ===
  true;
const day: DayClock = {
  label: (minutes) =>
    new Date(
      2000,
      0,
      1,
      Math.floor(minutes / 60),
      minutes % 60,
    ).toLocaleTimeString(
      [],
      TWELVE_HOUR && minutes % 60 === 0
        ? { hour: 'numeric' }
        : { hour: 'numeric', minute: '2-digit' },
    ),
  minutes: (at) => {
    const date = new Date(at * 1000);
    return date.getHours() * 60 + date.getMinutes();
  },
};

type Loaded = { view: AlarmView } | { missing: true };

async function load(signal: AbortSignal): Promise<Loaded> {
  const response = await fetch(ROUTE, { signal, cache: 'no-store' });
  const reply = readReply(
    response.status,
    await response.json().catch(() => null),
  );
  if ('error' in reply) throw new Error(reply.error);
  return reply;
}

async function send(body: AlarmAction): Promise<AlarmView> {
  const response = await fetch(ROUTE, {
    method: 'POST',
    cache: 'no-store',
    signal: AbortSignal.timeout(15000),
    headers: {
      'Content-Type': 'application/json',
      'X-Bloom-Action': 'guardian-alarm',
    },
    body: JSON.stringify(body),
  });
  const reply = readReply(
    response.status,
    await response.json().catch(() => null),
    true,
  );
  if ('view' in reply) return reply.view;
  throw new Error('error' in reply ? reply.error : TEXT.saveFailed);
}

/** More › Settings › Notifications › Offline notices (pass 2: a fold row there, opened by
 * settings#offline-notices): "Tell me if this Mac goes offline", the opt-in offline notices
 * (Guardian G7). An ordinary phone notification when this Mac stops checking in with
 * bloomformac.com while it should be running. Shown wherever the build has offline notices;
 * only the Mac can turn them on, the phone can pause, test or turn them off. */
export function OutsideAlarm({
  remote: remoteProp = false,
}: {
  remote?: boolean;
}) {
  const active = useScreenActive();
  const visible = usePageVisible();
  const [view, setView] = useState<AlarmView | null>(null);
  const [missing, setMissing] = useState(false);
  const [readError, setReadError] = useState('');
  const [consent, setConsent] = useState(false);
  const [grace, setGrace] = useState(900);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [confirmOff, setConfirmOff] = useState(false);
  const revision = useRef(0);
  // 404s since the last good read (nextMisses: hiding needs two).
  const misses = useRef(0);
  const remote = remoteProp || !!view?.remote;
  const interval = pollMs(view);
  // Privacy's Offline notices row opens this fold (and the Notifications fold around it).
  const asked = useRequestedSection('offline-notices');
  const [open, setOpen] = useState(false);
  useEffect(() => {
    if (asked) setOpen(true);
  }, [asked]);

  useEffect(() => {
    if (!active || !visible || missing) return;
    return startChartPolling<{ value: Loaded; revision: number }>({
      load: async (signal) => {
        const at = revision.current;
        return { value: await load(signal), revision: at };
      },
      intervalMs: interval,
      onValue: ({ value, revision: at }) => {
        const next = nextMisses(misses.current, value);
        misses.current = next.misses;
        if (next.hide) setMissing(true);
        if (!('view' in value) || at !== revision.current) return; // a write answered meanwhile
        setView(value.view);
        setReadError('');
      },
      onError: (e) => setReadError(e.message),
    });
  }, [active, visible, missing, interval]);

  async function act(body: AlarmAction) {
    if (busy) return;
    setBusy(true);
    setError('');
    revision.current++;
    try {
      setView(await send(body));
    } catch (e) {
      setError(
        e instanceof Error && e.name !== 'TimeoutError'
          ? e.message
          : TEXT.interrupted,
      );
    } finally {
      revision.current++;
      setBusy(false);
    }
  }

  if (missing || !view || !cardShown(view)) return null;
  const now = Date.now() / 1000;
  const status = statusLine(view, clock, day);
  const phoneOff = phoneOffLine(view);
  const problem = problemLine(view, clock);
  const paused = pauseLine(view, now, clock);
  const pause = pauseMenu(view, now);
  const test = testLine(view, clock);
  const resume = resumeLine(view, clock);
  const testWait = testBlocked(view, now);
  const on = view.enabled;
  const blocker = enableBlocker(view, consent, remote);
  const settings = view.settings;
  const id = idLine(view);

  const attention = !!(phoneOff || problem);
  return (
    <FoldRow
      id="offline-notices"
      className="guardian-outside-alarm"
      label="Offline notices"
      line={
        <>
          {view.phase === 'on'
            ? paused
              ? TEXT.paused
              : 'On'
            : view.phase === 'starting'
              ? TEXT.turningOn
              : view.phase === 'turning-off'
                ? 'Turning off…'
                : `Off · ${TEXT.title.toLowerCase()}`}
          {attention && (
            <>
              {' · '}
              <span className="std-state" data-tone="warn">
                needs attention
              </span>
            </>
          )}
        </>
      }
      open={open}
      onToggle={setOpen}
    >
      <div className="demand-notifications">
        <div>
          {view.development && (
            <p className="small muted">{developmentLine(view)}</p>
          )}
          {status && (
            <p className="small muted" role="status">
              {status}
            </p>
          )}
          {phoneOff && (
            <p className="notice" role="alert">
              {phoneOff}
            </p>
          )}
          {problem && (
            <p className="notice" role="alert">
              {problem}
            </p>
          )}
          {resume && (
            <p className="small muted" role="status">
              {resume}
            </p>
          )}
          {paused && <p className="small muted">{paused}</p>}
          {test && (
            <p
              className={view.test?.error ? 'notice' : 'small muted'}
              role="status"
            >
              {test}
            </p>
          )}
          {!on && !view.deletion.pending && (
            <>
              <p className="small muted">
                {shortExplain(grace)}{' '}
                <InfoTip label="How offline notices work">
                  {explainText(grace)}
                </InfoTip>
              </p>
              <details className="demand-alert-history">
                <summary>{TEXT.details}</summary>
                <p className="small muted">{TEXT.sent}</p>
                <p className="small muted">{TEXT.sealed}</p>
                <p className="small muted">{TEXT.never}</p>
                <p className="small muted">{TEXT.kept}</p>
                <a
                  className="text-link"
                  href={view.privacyUrl}
                  target="_blank"
                  rel="noreferrer"
                >
                  {TEXT.privacy}
                </a>
              </details>
              {!remote && view.phoneReady && (
                <>
                  <label className="manager-excursions">
                    <input
                      type="checkbox"
                      checked={consent}
                      onChange={(e) => setConsent(e.target.checked)}
                    />
                    <span>
                      <strong>{TEXT.consentTitle}</strong>
                      <small>{TEXT.consent}</small>
                    </span>
                  </label>
                  <label className="tune-input">
                    <span>{TEXT.waitBefore}</span>
                    <select
                      aria-label={TEXT.waitLabel}
                      value={grace}
                      onChange={(e) => setGrace(Number(e.target.value))}
                    >
                      {view.graces.map((g) => (
                        <option key={g} value={g}>
                          {graceLabel(g)}
                        </option>
                      ))}
                    </select>
                    <span>{TEXT.waitAfter}</span>
                  </label>
                </>
              )}
              {blocker && <p className="small muted">{blocker}</p>}
            </>
          )}
          {on && (
            <>
              <p className="small muted">
                {shortExplain(settings.graceSec)}{' '}
                <InfoTip label="How offline notices work">
                  {explainText(settings.graceSec)} {TEXT.closed}{' '}
                  {TEXT.lidDetail}
                </InfoTip>
              </p>
              <div className="optimizer-quick-actions">
                <label className="tune-input">
                  <span>{TEXT.waitBefore}</span>
                  <select
                    aria-label={TEXT.waitLabel}
                    value={settings.graceSec}
                    disabled={busy || remote}
                    onChange={(e) =>
                      void act({
                        action: 'settings',
                        settings: { graceSec: Number(e.target.value) },
                      })
                    }
                  >
                    {view.graces.map((g) => (
                      <option key={g} value={g}>
                        {graceLabel(g)}
                      </option>
                    ))}
                  </select>
                  <span>{TEXT.waitAfter}</span>
                </label>
              </div>
              <label className="manager-excursions">
                <input
                  type="checkbox"
                  role="switch"
                  aria-checked={settings.lidAlert}
                  checked={settings.lidAlert}
                  disabled={busy || remote}
                  onChange={(e) =>
                    void act({
                      action: 'settings',
                      settings: { lidAlert: e.target.checked },
                    })
                  }
                />
                <span>
                  <strong>{TEXT.lid}</strong>
                </span>
              </label>
              <label className="manager-excursions">
                <input
                  type="checkbox"
                  role="switch"
                  aria-checked={settings.duringQuiet}
                  checked={settings.duringQuiet}
                  disabled={busy || remote || !quietSwitchUsable(view)}
                  onChange={(e) =>
                    void act({
                      action: 'settings',
                      settings: { duringQuiet: e.target.checked },
                    })
                  }
                />
                <span>
                  <strong>{TEXT.quiet}</strong>
                  <small>{quietText(view, day)}</small>
                </span>
              </label>
              {id && <p className="small muted">{id}</p>}
            </>
          )}
          {view.incidents.length > 0 && (
            <details className="demand-alert-history">
              <summary>{historyTitle(view)}</summary>
              {view.incidents.map((incident) => (
                <p className="small muted" key={incident.id}>
                  {incidentLine(incident, clock)}
                </p>
              ))}
            </details>
          )}
          {readError && (
            <p className="notice" role="status">
              {notLiveLine(readError)}
            </p>
          )}
          {error && (
            <p className="notice" role="alert">
              {error}
            </p>
          )}
          {/* Every data switch, these check-ins' row included, is listed in Privacy: the next
            card on this screen since pass 2, so no pointer here. */}
        </div>
        {!on && !view.deletion.pending && !remote && (
          <Button
            type="button"
            variant="outline"
            disabled={busy || !!blocker}
            onClick={() =>
              void act({
                action: 'enable',
                consent: true,
                settings: { graceSec: grace },
              })
            }
          >
            {busy ? TEXT.turningOn : TEXT.turnOn}
          </Button>
        )}
        {on && (
          <>
            <Button
              type="button"
              variant="outline"
              disabled={busy || view.phase !== 'on' || !!testWait}
              title={testWait ?? undefined}
              onClick={() => void act({ action: 'test' })}
            >
              {TEXT.test}
            </Button>
            <label className="tune-input">
              <select
                aria-label={TEXT.pauseLabel}
                value=""
                disabled={busy}
                onChange={(e) => {
                  const choice = e.target.value as SnoozeChoice;
                  if (choice) void act({ action: 'snooze', choice });
                }}
              >
                <option value="">{pause.text}</option>
                {pause.choices.map(([choice, label]) => (
                  <option key={choice} value={choice}>
                    {label}
                  </option>
                ))}
              </select>
            </label>
            {confirmOff ? (
              <>
                <Button
                  type="button"
                  variant="outline"
                  disabled={busy}
                  onClick={() => {
                    setConfirmOff(false);
                    void act({ action: 'disable' });
                  }}
                >
                  {TEXT.confirmOff}
                </Button>
                <Button
                  type="button"
                  variant="ghost"
                  onClick={() => setConfirmOff(false)}
                >
                  {TEXT.keepOn}
                </Button>
              </>
            ) : (
              <Button
                type="button"
                variant="outline"
                disabled={busy}
                onClick={() => setConfirmOff(true)}
              >
                {TEXT.turnOff}
              </Button>
            )}
          </>
        )}
        {view.phase === 'turning-off' && (
          <Button
            type="button"
            variant="outline"
            disabled={busy}
            onClick={() => void act({ action: 'retry-delete' })}
          >
            {TEXT.retry}
          </Button>
        )}
      </div>
    </FoldRow>
  );
}

/** More → Settings → Privacy: the Offline notices row (lib/privacy.ts's words). They're set
 * up in this card (the check-in consent, the wait, a phone that gets notifications), so the
 * row says whether they're on and opens the card. Hidden where the route answers 404, and
 * `onMissing` then tells the section, so its lead stops naming offline notices too. */
export function OfflineNoticesRow({
  onMissing,
}: {
  onMissing?: () => void;
} = {}) {
  const active = useScreenActive();
  const { navigate } = useAppNavigation();
  const [view, setView] = useState<AlarmView | null>(null);
  const [missing, setMissing] = useState(false);
  useEffect(() => {
    if (!active) return;
    const control = new AbortController();
    load(control.signal)
      .then((value) => {
        if ('view' in value) setView(value.view);
        else {
          setMissing(true);
          onMissing?.();
        }
      })
      .catch(() => {
        /* The row still links to the card, which says what's wrong. */
      });
    return () => control.abort();
  }, [active, onMissing]);
  if (missing) return null;
  const row = privacyRow('offline-notices');
  const state = !view
    ? null
    : view.phase === 'on'
      ? 'On'
      : view.phase === 'starting'
        ? TEXT.turningOn
        : view.phase === 'turning-off'
          ? 'Turning off…'
          : 'Off';
  // Pass 2: Notifications are on this screen too, so the row is the kit's › row to their fold.
  return (
    <div className="privacy-row privacy-nav-row">
      <NavRow
        label={
          <>
            {row.title}
            {state && <span className="privacy-state">{state}</span>}
          </>
        }
        line={row.line}
        onClick={() => navigate(OFFLINE_NOTICES_TARGET)}
      />
    </div>
  );
}
