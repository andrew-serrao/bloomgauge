'use client';
import { recordSupportIssue } from '@/lib/support-issues';
import { useCallback, useEffect, useRef, useState } from 'react';
import { useScreenActive } from './app-navigation';
import { forgetShared, sharedGet } from '@/lib/shared-get';
import { useOverviewCard } from '@/lib/overview-cards';
import { USAGE_CHOICE_EVENT } from '@/lib/feature-counts';
import { PRIVACY_PLACE, privacyRow } from '@/lib/privacy';

type UsageStatus = {
  schema: 1;
  appVersion: string;
  localOnly: boolean;
  enabled: boolean;
  consentSaved: boolean;
  deletionPending: boolean;
  sending: boolean;
  lastSentAt: number | null;
  lastError: string | null;
  invitationEligible?: boolean;
  invitationOffered?: boolean;
  /** A test build (native/installation.py test_build): no reports, and it can't be turned on. */
  testBuild?: boolean;
};
type UsageAction =
  | { action: 'consent'; enabled: boolean }
  | {
      action:
        | 'retry-delete'
        | 'dashboard-opened'
        | 'offer-invitation'
        | 'dismiss-invitation';
    };
// Also tells the page's anonymous feature counts to ask the Mac again (lib/feature-counts.ts).
const changedEvent = USAGE_CHOICE_EVENT;
const privacyUrl = 'https://bloomgauge.io/privacy';

function validStatus(value: unknown): value is UsageStatus {
  const status = value as UsageStatus | null;
  return (
    !!status &&
    status.schema === 1 &&
    typeof status.appVersion === 'string' &&
    typeof status.localOnly === 'boolean' &&
    typeof status.enabled === 'boolean' &&
    typeof status.consentSaved === 'boolean' &&
    typeof status.deletionPending === 'boolean' &&
    !(status.enabled && status.deletionPending) &&
    typeof status.sending === 'boolean' &&
    (status.lastSentAt === null ||
      (typeof status.lastSentAt === 'number' &&
        Number.isFinite(status.lastSentAt) &&
        status.lastSentAt >= 0)) &&
    (status.lastError === null || typeof status.lastError === 'string')
  );
}

async function usageRequest(action?: UsageAction): Promise<UsageStatus> {
  if (!action) {
    const result = await sharedGet(
      '/api/usage',
      30000,
      undefined,
      async (response) => {
        if (!response.ok) throw Error('Usage sharing status is unavailable.');
        return response.json();
      },
    );
    if (!validStatus(result))
      throw Error('Usage sharing status could not be verified.');
    return result;
  }
  forgetShared('/api/usage');
  const response = await fetch('/api/usage', {
    method: action ? 'POST' : 'GET',
    ...(action
      ? {
          headers: {
            'Content-Type': 'application/json',
            'X-Bloom-Action': 'usage',
          },
          body: JSON.stringify(action),
        }
      : {}),
    cache: 'no-store',
    signal: AbortSignal.timeout(10000),
  });
  if (!response.ok) throw Error('Usage sharing status is unavailable.');
  const result: unknown = await response.json();
  if (!validStatus(result))
    throw Error('Usage sharing status could not be verified.');
  return result;
}

// Mounted by the dashboard after a snapshot has loaded, outside setup. A daily
// flag requires a visible page, rather than the collector's background activity.
export function useDashboardUsage(active: boolean) {
  const recordedDay = useRef<string | null>(null);
  useEffect(() => {
    if (!active) return;
    let stopped = false,
      pending = false;
    async function record() {
      if (stopped || pending || document.visibilityState !== 'visible') return;
      const day = new Date().toISOString().slice(0, 10);
      if (recordedDay.current === day) return;
      pending = true;
      try {
        const status = await usageRequest();
        if (stopped || document.visibilityState !== 'visible') return;
        if (!status.enabled || !status.consentSaved || status.deletionPending) {
          recordedDay.current = null;
          return;
        }
        const result = await usageRequest({ action: 'dashboard-opened' });
        if (
          !stopped &&
          result.enabled &&
          result.consentSaved &&
          !result.deletionPending
        )
          recordedDay.current = day;
      } catch {
        /* Optional reporting never interrupts the dashboard. */
      } finally {
        pending = false;
      }
    }
    const changed = () => {
      recordedDay.current = null;
      void record();
    };
    const visible = () => {
      void record();
    };
    void record();
    const timer = setInterval(visible, 60000);
    window.addEventListener(changedEvent, changed);
    document.addEventListener('visibilitychange', visible);
    return () => {
      stopped = true;
      clearInterval(timer);
      window.removeEventListener(changedEvent, changed);
      document.removeEventListener('visibilitychange', visible);
    };
  }, [active]);
}

export function UsageInvitation({ active }: { active: boolean }) {
  const [offered, setOffered] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const claim = useRef<Promise<UsageStatus> | null>(null);
  const busy = useRef(false),
    dismissed = useRef(false);
  useEffect(() => {
    if (!active) return;
    let stopped = false,
      reading = false;
    async function check() {
      if (
        stopped ||
        reading ||
        busy.current ||
        dismissed.current ||
        document.visibilityState !== 'visible'
      )
        return;
      reading = true;
      try {
        const status = await usageRequest();
        if (stopped || document.visibilityState !== 'visible') return;
        if (
          status.localOnly ||
          status.enabled ||
          status.deletionPending ||
          !status.consentSaved ||
          status.lastError
        ) {
          setOffered(false);
          return;
        }
        if (!claim.current && status.invitationEligible === true) {
          claim.current = usageRequest({ action: 'offer-invitation' });
        }
        if (claim.current) {
          const result = await claim.current;
          if (
            !stopped &&
            !dismissed.current &&
            !busy.current &&
            !result.localOnly &&
            !result.enabled &&
            result.invitationOffered === true
          )
            setOffered(true);
        }
      } catch {
        /* Optional invitation fails quietly; settings remain available. */
      } finally {
        reading = false;
      }
    }
    const changed = () => {
      dismissed.current = true;
      setOffered(false);
    };
    const timer = window.setTimeout(() => void check(), 5000);
    const repeat = window.setInterval(() => void check(), 60000);
    const visible = () => {
      void check();
    };
    document.addEventListener('visibilitychange', visible);
    window.addEventListener(changedEvent, changed);
    return () => {
      stopped = true;
      window.clearTimeout(timer);
      window.clearInterval(repeat);
      document.removeEventListener('visibilitychange', visible);
      window.removeEventListener(changedEvent, changed);
    };
  }, [active]);

  async function choose(share: boolean) {
    if (busy.current) return;
    busy.current = true;
    setSaving(true);
    setError('');
    try {
      const result = await usageRequest(
        share
          ? { action: 'consent', enabled: true }
          : { action: 'dismiss-invitation' },
      );
      if (
        result.localOnly ||
        (share &&
          (!result.enabled || !result.consentSaved || result.deletionPending))
      )
        throw Error();
      dismissed.current = true;
      setOffered(false);
      if (share) window.dispatchEvent(new Event(changedEvent));
    } catch {
      setError(
        `Could not confirm your choice. Try again, or change it in ${PRIVACY_PLACE}.`,
      );
    } finally {
      busy.current = false;
      setSaving(false);
    }
  }
  useOverviewCard('usage-invitation', active && offered);
  if (!active || !offered) return null;
  return (
    <section
      className="panel usage-invitation"
      aria-labelledby="usage-invitation-title"
    >
      <div>
        <p className="eyebrow">Optional · asked once</p>
        <h2 id="usage-invitation-title">Help shape BloomGauge.</h2>
        <p>
          Share basic setup and feature-use reports so we can see what works and
          where to improve. Your choice won’t affect any features.
        </p>
        <details>
          <summary>Exactly what is shared</summary>
          <p>
            App and macOS versions, chip family, RAM range, a broad setup-error
            category, daily yes/no indicators for setup, dashboard, Manager
            and phone use, and anonymous usage data (see the privacy notice);
            older versions may include historical access flags. A random
            reporting ID is separate from your installation ID.
          </p>
          <p>
            No names, email, earnings, account credentials, prompts, raw logs or
            private phone links. Reports are kept for 30 days. Sharing can be
            turned off and reports deleted in {PRIVACY_PLACE}.
          </p>
          <a
            className="text-link"
            href={privacyUrl}
            target="_blank"
            rel="noreferrer"
          >
            Read the privacy notice ↗
          </a>
        </details>
      </div>
      <div className="usage-invitation-actions">
        <button
          type="button"
          className="setup-primary"
          disabled={saving}
          onClick={() => void choose(true)}
        >
          {saving ? 'Saving…' : 'Share optional usage'}
        </button>
        <button
          type="button"
          className="secondary-button"
          disabled={saving}
          onClick={() => void choose(false)}
        >
          No thanks
        </button>
        <small>We won’t ask again. You can change this later.</small>
      </div>
      {error && (
        <p className="notice" role="alert">
          {error}
        </p>
      )}
    </section>
  );
}

/** More → Settings → Privacy: Share beta usage reports, the opt-in usage reporting that lived
 * in About until beta 56 (Andrew, Oct 6 20:1x: kept, only its home moved). Same endpoint and
 * behaviour: on saves consent; off stops reports and asks the website to delete them, and the
 * row shows that deletion until it's confirmed. Changed only on the Mac (`localOnly` on the
 * phone); a test build never shares. */
export function BetaUsageSetting() {
  const active = useScreenActive();
  const [status, setStatus] = useState<UsageStatus | null>(null);
  const [error, setError] = useState('');
  const [message, setMessage] = useState('');
  const [saving, setSaving] = useState(false);
  const epoch = useRef(0),
    busy = useRef(false);
  const latest = useRef<UsageStatus | null>(null);
  latest.current = status;
  const refresh = useCallback(async () => {
    if (busy.current) return;
    const own = ++epoch.current;
    try {
      const result = await usageRequest();
      if (own === epoch.current) {
        setStatus(result);
        setError('');
        setMessage('');
      }
    } catch {
      if (own === epoch.current) {
        setStatus(null);
        setMessage('');
        setError(
          'Could not confirm beta usage reports. Refresh to check your saved choice.',
        );
      }
    }
  }, []);
  useEffect(() => {
    if (!active) return;
    const visible = () => {
      if (document.visibilityState === 'visible') void refresh();
    };
    visible();
    const timer = setInterval(() => {
      if (latest.current?.deletionPending || latest.current?.sending) visible();
    }, 15000);
    window.addEventListener(changedEvent, visible);
    document.addEventListener('visibilitychange', visible);
    return () => {
      epoch.current++;
      clearInterval(timer);
      window.removeEventListener(changedEvent, visible);
      document.removeEventListener('visibilitychange', visible);
    };
  }, [active, refresh]);

  async function change(action: UsageAction) {
    if (busy.current || !status || status.localOnly) return;
    busy.current = true;
    const own = ++epoch.current;
    setSaving(true);
    setMessage('');
    setError('');
    try {
      const result = await usageRequest(action);
      if (own !== epoch.current) return;
      const expectedEnabled = action.action === 'consent' && action.enabled;
      if (
        result.localOnly ||
        result.enabled !== expectedEnabled ||
        (expectedEnabled && !result.consentSaved)
      ) {
        throw Error('The requested sharing choice was not confirmed.');
      }
      setStatus(result);
      // Off: say once the website confirmed the deletion (pending shows its own block).
      if (!result.enabled && result.consentSaved && !result.deletionPending)
        setMessage('Off. Your reports were deleted.');
      window.dispatchEvent(new Event(changedEvent));
    } catch {
      if (own === epoch.current) {
        setStatus(null);
        setError(
          'Could not confirm the change. Refresh to check reports and deletion.',
        );
        recordSupportIssue('action', 'help');
      }
    } finally {
      busy.current = false;
      setSaving(false);
    }
  }

  const row = privacyRow('beta-usage');
  // Changeable only on the Mac, outside a test build, with the last choice saved and no
  // deletion still on its way.
  const locked =
    !status ||
    status.localOnly ||
    !!status.testBuild ||
    !status.consentSaved ||
    status.deletionPending;
  return (
    <div className="privacy-row-group">
      <label className="support-auto-setting privacy-row">
        <input
          type="checkbox"
          role="switch"
          aria-checked={!!status?.enabled}
          checked={!!status?.enabled}
          disabled={saving || locked}
          onChange={(event) =>
            void change({ action: 'consent', enabled: event.target.checked })
          }
        />
        <span>
          <strong>{row.title}</strong>
          <small>{row.line}</small>
          {status?.localOnly ? (
            <small>Change this in BloomGauge on your Mac.</small>
          ) : status?.testBuild ? (
            <small>Off in test builds: nothing is shared.</small>
          ) : null}
          {message && <small role="status">{message}</small>}
        </span>
      </label>
      {status && !status.localOnly && !status.consentSaved && (
        <div className="usage-sharing-pending" role="alert">
          <strong>
            Reports are stopped for this session, but BloomGauge could not save
            that choice. Keep BloomGauge open and retry before quitting.
          </strong>
          <button
            type="button"
            className="secondary-button"
            disabled={saving}
            onClick={() => void change({ action: 'retry-delete' })}
          >
            {saving ? 'Retrying…' : 'Retry deletion'}
          </button>
        </div>
      )}
      {status &&
        !status.localOnly &&
        status.consentSaved &&
        status.deletionPending && (
          <div className="usage-sharing-pending" role="status">
            <strong>Off. Deletion is pending.</strong>
            <p>
              No new reports are sent. BloomGauge retries the deletion when this
              Mac is online. Keep BloomGauge running, or retry now.
            </p>
            <button
              type="button"
              className="secondary-button"
              disabled={saving || status.sending}
              onClick={() => void change({ action: 'retry-delete' })}
            >
              {saving || status.sending
                ? 'Requesting deletion…'
                : 'Retry deletion'}
            </button>
          </div>
        )}
      {status?.enabled && status.lastError && (
        <p className="footnote" role="status">
          The last report could not be confirmed. BloomGauge will retry; your
          features are unaffected.
        </p>
      )}
      {error && (
        <p className="notice" role="alert">
          {error}{' '}
          <button
            type="button"
            className="text-link"
            disabled={saving}
            onClick={() => void refresh()}
          >
            Refresh status
          </button>
        </p>
      )}
    </div>
  );
}
