'use client';
import { useEffect, useRef, useState } from 'react';
import { Button } from '@/components/ui/button';
import { InfoTip } from './info-tip';
import type { CacheAuthorization } from '@/lib/manual-control';
import {
  cachePermissionOpenKey,
  cachePermissionResult,
  cachePermissionMessage,
} from '@/lib/cache-permission';

/** Tells the menu bar panel (it shares this page's storage) that the macOS dialog is open, so
 * its Stop waits as this window's does (lib/cache-permission.ts). Optional storage. */
function markOpen(open: boolean) {
  try {
    if (open) localStorage.setItem(cachePermissionOpenKey, String(Date.now()));
    else localStorage.removeItem(cachePermissionOpenKey);
  } catch {
    /* Optional storage. */
  }
}

export function CacheRecoveryPermission({
  authorization,
  remote = false,
  locked = false,
  fresh,
  onRefresh,
  onBusy,
}: {
  authorization?: CacheAuthorization;
  remote?: boolean;
  locked?: boolean;
  fresh: boolean;
  onRefresh: () => void;
  onBusy: (value: boolean) => void;
}) {
  const [message, setMessage] = useState(''),
    [busy, setBusy] = useState(false),
    [native, setNative] = useState(false);
  const pending = useRef(''),
    refresh = useRef(onRefresh),
    notify = useRef(onBusy);
  refresh.current = onRefresh;
  notify.current = onBusy;
  useEffect(() => {
    setNative(
      !!(
        window as Window & {
          webkit?: { messageHandlers?: { bloomAccount?: unknown } };
        }
      ).webkit?.messageHandlers?.bloomAccount,
    );
    function receive(event: Event) {
      if (!pending.current) return;
      const result = cachePermissionResult(
        (event as CustomEvent).detail,
        pending.current,
      );
      if (!result) return;
      pending.current = '';
      setBusy(false);
      notify.current(false);
      markOpen(false);
      setMessage(cachePermissionMessage(result.status));
      refresh.current();
    }
    window.addEventListener('bloom-cache-permission-result', receive);
    return () => {
      window.removeEventListener('bloom-cache-permission-result', receive);
      if (pending.current) markOpen(false);
    };
  }, []);
  useEffect(() => {
    if (message.startsWith('Setup finished.') && authorization) {
      setMessage(
        authorization.status === 'ready'
          ? 'Cache cleanup is on.'
          : authorization.status === 'required'
            ? 'Not enabled. Nothing else changed.'
            : authorization.detail,
      );
    }
  }, [authorization?.checkedAt]); // Only a new backend check can confirm the result.
  function change(action: 'cache-setup' | 'cache-remove') {
    if (busy || locked || !fresh || remote) return;
    const bridge = (
      window as Window & {
        webkit?: {
          messageHandlers?: {
            bloomAccount?: {
              postMessage: (data: {
                action: string;
                requestId: string;
              }) => void;
            };
          };
        };
      }
    ).webkit?.messageHandlers?.bloomAccount;
    if (!bridge) {
      setMessage('Open BloomGauge on your Mac to change this.');
      return;
    }
    const requestId = crypto.randomUUID();
    pending.current = requestId;
    setBusy(true);
    notify.current(true);
    markOpen(true);
    setMessage('Finish or cancel the macOS dialog. No model starts.');
    try {
      bridge.postMessage({ action, requestId });
    } catch {
      pending.current = '';
      setBusy(false);
      notify.current(false);
      markOpen(false);
      setMessage(
        'Could not open the permission dialog. Reopen BloomGauge and try again.',
      );
    }
  }
  const ready = authorization?.status === 'ready';
  return (
    <details className="cache-recovery-permission" open={!ready}>
      <summary>
        Cache cleanup ·{' '}
        {!fresh
          ? 'Checking'
          : ready
            ? 'On'
            : authorization?.status === 'required'
              ? 'Off'
              : 'Unknown'}
      </summary>
      {/* The Mac's own reading only when it isn't a plain On or Off (it says what to do). */}
      {fresh &&
        authorization?.detail &&
        !['ready', 'required'].includes(authorization.status) && (
          <p>{authorization.detail}</p>
        )}
      <div className="provider-actions">
        {!remote && native && (
          <Button
            variant="outline"
            disabled={locked || busy || !fresh}
            onClick={() => change(ready ? 'cache-remove' : 'cache-setup')}
          >
            {busy
              ? 'Waiting for macOS'
              : ready
                ? 'Remove cache permission'
                : 'Enable cache cleanup'}
          </Button>
        )}
        {/* No Check permission: the answer from the macOS dialog is read right away (receive) and
            the status is read again every 2 s, so Refresh status below says the same (Oct 24). */}
        {/* The how and why, one tap away (Andrew, Oct 8: fewer words). Not in <summary>: a
            tap on the open text would fold the section. */}
        <InfoTip label="About cache cleanup">
          Optional. One administrator approval lets BloomGauge clear macOS’s
          file cache (purge, no arguments) without a password when a model
          needs more memory to load. It’s used only when eligible, and memory is
          checked again before loading.
        </InfoTip>
      </div>
      {(remote || !native) && (
        <p className="footnote">Change this in BloomGauge on your Mac.</p>
      )}
      {message && <p role="status">{message}</p>}
    </details>
  );
}
