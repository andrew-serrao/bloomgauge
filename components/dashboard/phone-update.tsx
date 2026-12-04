'use client';
import { useEffect, useRef, useState } from 'react';
import { useOverviewCard } from '@/lib/overview-cards';
import { usePageVisible } from '@/lib/use-page-visibility';
import {
  phoneUpdateCard,
  phoneUpdateWords,
  readPhoneUpdate,
  refusalOf,
  UPDATE_INSTALL_ACTION,
  UPDATE_INSTALL_PATH,
  type PhoneUpdate,
} from '@/lib/update-remote';

const POLL_MS = 60000;
const ASKED_POLL_MS = 10000;

/** Overview on the phone: "An update is waiting on this Mac" with Install now (lib/update-
 * remote.ts). Read every minute while `active` and the page is visible (every 10 s while an
 * install is on its way); nothing on the Mac's own page, which has its App updates panel. */
export function PhoneUpdateNotice({ active }: { active: boolean }) {
  const visible = usePageVisible();
  const [view, setView] = useState<PhoneUpdate | null>(null);
  const [refusal, setRefusal] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [version, setVersion] = useState(0);
  const sending = useRef(false);
  const mac = view !== null && !view.remote;
  const soon = !!view && (view.asked || view.status === 'installing');
  useEffect(() => {
    if (!active || !visible || mac) return;
    const control = new AbortController();
    let timer: ReturnType<typeof setTimeout> | undefined;
    let again = true;
    const read = async () => {
      try {
        const response = await fetch(UPDATE_INSTALL_PATH, {
          cache: 'no-store',
          signal: control.signal,
        });
        if (response.status === 404 || response.status === 403) {
          again = false; // an app without updates, or the setup preview
          setView(null);
          return;
        }
        if (response.ok) setView(readPhoneUpdate(await response.json()));
      } catch {
        /* Kept: tried again below (the Mac restarting answers nothing for a few seconds). */
      } finally {
        if (again && !control.signal.aborted)
          timer = setTimeout(read, soon ? ASKED_POLL_MS : POLL_MS);
      }
    };
    void read();
    return () => {
      control.abort();
      clearTimeout(timer);
    };
  }, [active, visible, mac, soon, version]);
  const card = phoneUpdateCard(view, refusal);
  useOverviewCard('phone-update', !!card);
  if (!card) return null;
  async function install() {
    if (sending.current) return;
    sending.current = true;
    setBusy(true);
    setRefusal(null);
    try {
      const response = await fetch(UPDATE_INSTALL_PATH, {
        method: 'POST',
        cache: 'no-store',
        signal: AbortSignal.timeout(15000),
        headers: {
          'Content-Type': 'application/json',
          'X-Bloom-Action': UPDATE_INSTALL_ACTION,
        },
        body: JSON.stringify({ action: 'install' }),
      });
      const value: unknown = await response.json().catch(() => null);
      const next = readPhoneUpdate(value);
      if (next) setView(next);
      if (!response.ok)
        setRefusal(refusalOf(value) ?? phoneUpdateWords.failed);
    } catch {
      setRefusal(phoneUpdateWords.failed);
    } finally {
      sending.current = false;
      setBusy(false);
      setVersion((n) => n + 1);
    }
  }
  return (
    <div className="app-location phone-update" role="status">
      <strong>{card.title}</strong>
      <p>{card.line}</p>
      {card.canInstall && (
        <button
          type="button"
          className="small-button"
          disabled={busy}
          onClick={() => void install()}
        >
          {phoneUpdateWords.button}
        </button>
      )}
    </div>
  );
}
