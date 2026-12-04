'use client';
// More › Settings › View from any browser (b57-browser-view; in user builds since 1.62:
// lib/browser-view.ts BROWSER_VIEW and native/browser_view.py). One switch, off
// by default: on, the Mac sends a read-only page of its earnings and status to a private link
// every 2 minutes. Turned on and off only on the Mac; the phone shows the state.
import './browser-view.css';
import { useEffect, useRef, useState } from 'react';
import { Check, Copy } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { startChartPolling } from '@/lib/chart-polling';
import { usePageVisible } from '@/lib/use-page-visibility';
import { useScreenActive } from './app-navigation';
import {
  BROWSER_VIEW_ACTION,
  BROWSER_VIEW_PATH,
  browserViewCopy as copy,
  browserViewShown,
  browserViewStatus,
  readBrowserView,
  type BrowserView,
} from '@/lib/browser-view';

async function send(
  body: { action: 'set'; on: boolean } | { action: 'new-link' },
): Promise<BrowserView> {
  const response = await fetch(BROWSER_VIEW_PATH, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      'X-Bloom-Action': BROWSER_VIEW_ACTION,
    },
    body: JSON.stringify(body),
    signal: AbortSignal.timeout(10000),
  });
  const value: unknown = await response.json().catch(() => null);
  const view = response.ok ? readBrowserView(value) : null;
  if (view) return view;
  const status =
    value && typeof value === 'object' && 'status' in value
      ? (value as { status?: unknown }).status
      : null;
  throw Error(status === 'mac_only' ? copy.macOnly : copy.notSaved);
}

export function BrowserViewSetting() {
  const visible = usePageVisible();
  const active = useScreenActive();
  const [view, setView] = useState<BrowserView | null>(null),
    [busy, setBusy] = useState(false),
    [error, setError] = useState(''),
    [copied, setCopied] = useState(false),
    [now, setNow] = useState(() => Date.now() / 1000);
  const box = useRef<HTMLInputElement>(null);
  useEffect(() => {
    if (!visible || !active || busy) return;
    return startChartPolling({
      issueContext: 'unknown',
      load: async (signal) => {
        const response = await fetch(BROWSER_VIEW_PATH, {
          cache: 'no-store',
          signal,
        });
        const value = response.ok
          ? readBrowserView(await response.json())
          : null;
        if (!value) throw Error(copy.notSaved);
        return value;
      },
      onValue: (value) => {
        setView(value);
        setNow(Date.now() / 1000);
      },
      onError: () => {},
      intervalMs: 30000,
    });
  }, [visible, active, busy]);
  if (!browserViewShown(view)) return null;
  const v = view!;
  const change = (
    body: { action: 'set'; on: boolean } | { action: 'new-link' },
  ) => {
    setBusy(true);
    setError('');
    send(body)
      .then((next) => {
        setView(next);
        setNow(Date.now() / 1000);
      })
      .catch((e) => setError(e instanceof Error ? e.message : copy.notSaved))
      .finally(() => setBusy(false));
  };
  const copyLink = async () => {
    if (!v.link) return;
    try {
      await navigator.clipboard.writeText(v.link);
      setCopied(true);
      setTimeout(() => setCopied(false), 2500);
    } catch {
      box.current?.focus();
      box.current?.select();
      setError(copy.selected);
    }
  };
  const line = v.on
    ? v.canManage
      ? browserViewStatus(v, now)
      : copy.macOnly
    : v.canManage
      ? copy.off
      : `${copy.off} ${copy.macOnly}`;
  return (
    <div id="browser-view" className="settings-row browser-view-setting">
      <label className="support-auto-setting">
        <input
          type="checkbox"
          role="switch"
          aria-checked={v.on}
          checked={v.on}
          disabled={busy || !v.canManage}
          onChange={(event) =>
            change({ action: 'set', on: event.target.checked })
          }
        />
        <span>
          <strong>{copy.title}</strong>
          <small>
            {line} {error}
          </small>
        </span>
      </label>
      {v.on && v.link && (
        <div className="phone-address browser-view-link">
          <label htmlFor="browser-view-url">{copy.linkLabel}</label>
          <div>
            <Input
              id="browser-view-url"
              ref={box}
              value={v.link}
              readOnly
              onFocus={(event) => event.target.select()}
            />
            <Button variant="outline" onClick={copyLink}>
              {copied ? <Check /> : <Copy />}
              {copied ? copy.copied : copy.copy}
            </Button>
            <Button
              variant="outline"
              disabled={busy}
              onClick={() => change({ action: 'new-link' })}
            >
              {copy.newLink}
            </Button>
          </div>
          <p className="footnote">{copy.note}</p>
        </div>
      )}
    </div>
  );
}
