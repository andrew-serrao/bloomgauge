'use client';
// More → Settings → Privacy (beta 56; Andrew, Tue Oct 6): every data switch in one place, one
// line each, in lib/privacy.ts's order and words. Each switch keeps its own behaviour and
// endpoint; only its home moved. The phone may turn a switch off, never on (each route says
// so with mac_only). Offline notices are set up in Notifications, so their row says whether
// they're on and opens them there (a Guardian part: builds without it show four rows).
import './help-privacy.css';
import { useCallback, useEffect, useState } from 'react';
import { FeatureCountsSetting } from './feature-counts';
import { ActivitySharingSetting } from './activity-sharing';
import { BetaUsageSetting } from './usage-sharing';
import { OfflineNoticesRow } from './optional-parts';
import {
  readAutoSend,
  writeAutoSend,
  SupportRequestError,
} from '@/lib/support-report';
import {
  readSetupCountsView,
  sendSetupCounts,
  setupCountsCopy,
  type SetupCountsView,
} from '@/lib/setup-counts';
import {
  PRIVACY_NOTICE_LABEL,
  PRIVACY_NOTICE_URL,
  privacyLeadFor,
  privacyRow,
  privacyTitle,
} from '@/lib/privacy';

const MAC_ONLY = 'Turn this on in BloomGauge on your Mac.';
const NOT_SAVED = 'Could not save. Try again.';

/** Send anonymous setup counts (native/setup_counts.py). Only a new install sends them, so on
 * an older one the row shows off and can't be turned on ("New installs only"). Off stops all
 * sending and discards counts not sent yet. */
export function SetupCountsSetting() {
  const [value, setValue] = useState<SetupCountsView | null>(null),
    [busy, setBusy] = useState(false),
    [error, setError] = useState('');
  useEffect(() => {
    const control = new AbortController();
    void readSetupCountsView(control.signal).then((view) => {
      if (!control.signal.aborted) setValue(view);
    });
    return () => control.abort();
  }, []);
  const row = privacyRow('setup-counts');
  return (
    <label className="support-auto-setting privacy-row">
      <input
        type="checkbox"
        role="switch"
        aria-checked={!!value?.on}
        checked={!!value?.on}
        disabled={busy || !value?.available}
        onChange={(event) => {
          const on = event.target.checked;
          setBusy(true);
          setError('');
          void sendSetupCounts({ action: 'set', on }).then(
            ({ view, macOnly }) => {
              setBusy(false);
              if (view) setValue(view);
              else setError(macOnly ? MAC_ONLY : NOT_SAVED);
            },
          );
        }}
      />
      <span>
        <strong>{setupCountsCopy.title}</strong>
        <small>
          {row.line} {error}
        </small>
      </span>
    </label>
  );
}

/** Send problem reports automatically: the same allowlisted report as a one-tap send. */
export function AutoSendSetting() {
  const [value, setValue] = useState<boolean | null>(null),
    [error, setError] = useState('');
  useEffect(() => {
    const control = new AbortController();
    readAutoSend(control.signal)
      .then(setValue)
      .catch(() => setValue(false));
    return () => control.abort();
  }, []);
  const row = privacyRow('auto-reports');
  return (
    <label className="support-auto-setting privacy-row">
      <input
        type="checkbox"
        role="switch"
        aria-checked={!!value}
        checked={!!value}
        disabled={value === null}
        onChange={(event) => {
          const next = event.target.checked;
          setError('');
          writeAutoSend(next, AbortSignal.timeout(10000))
            .then(setValue)
            .catch((e) =>
              setError(
                e instanceof SupportRequestError && e.status === 'mac_only'
                  ? MAC_ONLY
                  : NOT_SAVED,
              ),
            );
        }}
      />
      <span>
        <strong>{row.title}</strong>
        <small>
          {row.line} {error}
        </small>
      </span>
    </label>
  );
}

/** The section on More › Settings (#privacy). */
export function PrivacySettings() {
  // The lead names offline notices exactly while their row shows: the build has the row, and
  // its route hasn't answered 404 (the row then hides itself and says so).
  const [offlineShown, setOfflineShown] = useState(OfflineNoticesRow !== null);
  const offlineMissing = useCallback(() => setOfflineShown(false), []);
  return (
    <section
      id="privacy"
      className="panel settings-panel privacy-panel"
      aria-labelledby="privacy-title"
    >
      <div className="panel-heading">
        <h2 id="privacy-title">{privacyTitle}</h2>
      </div>
      <p className="privacy-lead">
        {privacyLeadFor(offlineShown)}{' '}
        <a
          className="text-link"
          href={PRIVACY_NOTICE_URL}
          target="_blank"
          rel="noreferrer"
        >
          {PRIVACY_NOTICE_LABEL} ↗
        </a>
      </p>
      <div className="privacy-rows">
        <FeatureCountsSetting />
        <ActivitySharingSetting />
        <SetupCountsSetting />
        <AutoSendSetting />
        <BetaUsageSetting />
        {OfflineNoticesRow && <OfflineNoticesRow onMissing={offlineMissing} />}
      </div>
    </section>
  );
}
