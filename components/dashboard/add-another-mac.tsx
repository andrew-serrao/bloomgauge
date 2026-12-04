'use client';
import { useEffect, useRef, useState, useSyncExternalStore } from 'react';
import { Check, Copy, Laptop, Share } from 'lucide-react';
import { Dialog, DialogContent, DialogTitle } from '@/components/ui/dialog';
import { usePageVisible } from '@/lib/use-page-visibility';
import { useOneTimeTurn, useOverviewCardsShowing } from '@/lib/overview-cards';
import {
  countFeature,
  finishFeatureTask,
  startFeatureTask,
} from '@/lib/feature-counts';
import {
  getServerSupportIssues,
  getSupportIssues,
  subscribeSupportIssues,
} from '@/lib/support-issues';
import {
  addAnotherMacLink,
  addAnotherMacQr,
  addAnotherMacText as text,
  addMacCardLocalKey,
  copyAddAnotherMacLink,
  readLocalAddMacChoice,
  shareAddAnotherMacLink,
  shareWay,
  shouldShowAddMacCard,
  validAddMacCardStatus,
  writeLocalAddMacChoice,
  type AddMacCardAction,
  type AddMacCardStatus,
  type LocalAddMacChoice,
} from '@/lib/add-another-mac';

// Add another Mac (phase A): the sheet with the static download link (a row on All Macs opens
// it), and the one-time Overview card. Nothing sent from here: the only requests are this Mac's
// own card state and QR code. (Anonymous feature counts note the sheet opening and the link or
// QR code reaching the person, through lib/feature-counts.ts.)

/**
 * The sheet's contents: what to do on the other Mac, the link with Copy link and Share…, and
 * in BloomGauge on the Mac a QR code for the iPhone. `share` is how Share… works here (none:
 * no button); `qr` shows the code.
 */
export function AddAnotherMacPanel({
  share,
  qr,
}: {
  share: 'mac' | 'browser' | null;
  qr: boolean;
}) {
  const [copied, setCopied] = useState(false);
  const [error, setError] = useState('');
  const [qrFailed, setQrFailed] = useState(false);
  const field = useRef<HTMLInputElement>(null);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  useEffect(
    () => () => {
      if (timer.current) clearTimeout(timer.current);
    },
    [],
  );
  async function copy() {
    setError('');
    if (await copyAddAnotherMacLink()) {
      finishFeatureTask('add_mac');
      setCopied(true);
      if (timer.current) clearTimeout(timer.current);
      timer.current = setTimeout(() => setCopied(false), 2500);
    } else {
      field.current?.focus();
      field.current?.select();
      setError(text.copyFailed);
    }
  }
  async function shareLink(button: HTMLElement) {
    setError('');
    const r = button.getBoundingClientRect();
    const shared = await shareAddAnotherMacLink({
      left: r.left,
      top: r.top,
      width: r.width,
      height: r.height,
    });
    if (shared) finishFeatureTask('add_mac');
    else setError(text.shareFailed);
  }
  return (
    <div className="add-mac-panel">
      <p>{text.sheetBody}</p>
      <p className="add-mac-requirements">{text.requirements}</p>
      <label className="add-mac-link-label" htmlFor="add-mac-link">
        {text.linkLabel}
      </label>
      <div className="add-mac-link">
        <input
          id="add-mac-link"
          ref={field}
          value={addAnotherMacLink}
          readOnly
          spellCheck={false}
          onFocus={(event) => event.target.select()}
        />
        <div className="add-mac-actions">
          <button
            type="button"
            className="action add-mac-copy"
            onClick={() => void copy()}
          >
            {copied ? (
              <Check size={16} aria-hidden="true" />
            ) : (
              <Copy size={16} aria-hidden="true" />
            )}
            <span aria-live="polite">{copied ? text.copied : text.copy}</span>
          </button>
          {share && (
            <button
              type="button"
              className="action add-mac-share"
              onClick={(event) => void shareLink(event.currentTarget)}
            >
              <Share size={16} aria-hidden="true" />
              {text.share}
            </button>
          )}
        </div>
      </div>
      {error && (
        <p className="notice" role="alert">
          {error}
        </p>
      )}
      {qr && !qrFailed && (
        <figure className="add-mac-qr">
          <img
            src={addAnotherMacQr}
            alt={text.qrAlt}
            width={164}
            height={164}
            onLoad={() => finishFeatureTask('add_mac')}
            onError={() => setQrFailed(true)}
          />
          <figcaption>{text.qrCaption}</figcaption>
        </figure>
      )}
    </div>
  );
}

/** The "Add another Mac" sheet. Share… and the QR code are worked out as it opens. */
export function AddAnotherMacSheet({
  open,
  onOpenChange,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  const share = open ? shareWay() : null;
  useEffect(() => {
    if (!open) return;
    countFeature('action.add_mac_opened');
    startFeatureTask('add_mac');
  }, [open]);
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="support-report-dialog add-mac-sheet">
        <DialogTitle>{text.sheetTitle}</DialogTitle>
        {open && <AddAnotherMacPanel share={share} qr={share === 'mac'} />}
      </DialogContent>
    </Dialog>
  );
}

// Let Overview's other cards load first, so this one never shows before (or instead of) them.
const SETTLE_MS = 8_000;
const POLL_MS = 120_000;

function recalled(): LocalAddMacChoice | null {
  try {
    return readLocalAddMacChoice(localStorage.getItem(addMacCardLocalKey));
  } catch {
    return null;
  }
}

function remember(choice: LocalAddMacChoice) {
  try {
    localStorage.setItem(addMacCardLocalKey, writeLocalAddMacChoice(choice));
  } catch {
    /* The Mac keeps the choice; this copy is only a fallback. */
  }
}

/**
 * Close the card for good: on the Mac, so the phone agrees and it survives restarts, and in
 * this browser in case the Mac can't be reached. The first choice is kept, as on the Mac.
 * Resolves with the Mac's reply.
 */
export async function saveAddMacChoice(
  action: AddMacCardAction,
): Promise<AddMacCardStatus | null> {
  const earlier = recalled();
  if (earlier?.saved) return null;
  const choice = earlier?.action ?? action;
  if (!earlier) remember({ action: choice, saved: false });
  try {
    const response = await fetch('/api/add-another-mac', {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'X-Bloom-Action': 'add-another-mac',
      },
      body: JSON.stringify({ action: choice }),
      signal: AbortSignal.timeout(10_000),
    });
    const value: unknown = await response.json();
    if (!response.ok || !validAddMacCardStatus(value) || !value.closed)
      return null;
    remember({ action: choice, saved: true });
    return value;
  } catch {
    return null; // Closed in this browser; sent again the next time the dashboard opens.
  }
}

/** "Have another Mac?": once on Overview, last in line of the one-time cards. */
export function AddAnotherMacCard({
  active,
  earning,
}: {
  /** Overview is the screen on show. */
  active: boolean;
  /** Fresh live readings: provider online, earnings confirmed and recent. */
  earning: boolean;
}) {
  const pageVisible = usePageVisible();
  const otherCards = useOverviewCardsShowing();
  const { prompt } = useSyncExternalStore(
    subscribeSupportIssues,
    getSupportIssues,
    getServerSupportIssues,
  );
  const [closedHere, setClosedHere] = useState(() => recalled() !== null);
  const [status, setStatus] = useState<AddMacCardStatus | null>(null);
  const [settled, setSettled] = useState(false);
  const [sheet, setSheet] = useState(false);
  const watching = active && earning && pageVisible && !closedHere;

  useEffect(() => {
    // A choice the Mac didn't get last time.
    const local = recalled();
    if (local && !local.saved) void saveAddMacChoice(local.action);
  }, []);

  useEffect(() => {
    // Each return to Overview waits again, while the other cards load their own state.
    if (!watching) return;
    const timer = window.setTimeout(() => setSettled(true), SETTLE_MS);
    return () => {
      window.clearTimeout(timer);
      setSettled(false);
    };
  }, [watching]);

  useEffect(() => {
    if (!watching || !settled) return;
    let stopped = false;
    async function load() {
      try {
        const response = await fetch('/api/add-another-mac', {
          cache: 'no-store',
          signal: AbortSignal.timeout(10_000),
        });
        const value: unknown = await response.json();
        if (!stopped)
          setStatus(response.ok && validAddMacCardStatus(value) ? value : null);
      } catch {
        if (!stopped) setStatus(null); // Optional: it just stays away.
      }
    }
    void load();
    const timer = window.setInterval(() => void load(), POLL_MS);
    return () => {
      stopped = true;
      window.clearInterval(timer);
    };
  }, [watching, settled]);

  function close(action: AddMacCardAction) {
    if (action === 'add') setSheet(true);
    void saveAddMacChoice(action).then((value) => {
      if (value) setStatus(value);
    });
    setClosedHere(true);
  }

  const wanted =
    settled &&
    shouldShowAddMacCard({
      status,
      closedHere,
      earning: watching,
      otherCards,
      problemPrompt: prompt !== null,
    });
  // One one-time card on screen at a time (lib/overview-cards).
  const turn = useOneTimeTurn('add-another-mac', wanted);
  return (
    <>
      {turn && (
        <section className="add-mac-card" aria-label={text.cardTitle}>
          <Laptop size={18} aria-hidden="true" />
          <p>
            <strong>{text.cardTitle}</strong> {text.cardBody}
          </p>
          <div className="add-mac-card-actions">
            <button
              type="button"
              className="add-mac-card-add"
              onClick={() => close('add')}
            >
              {text.button}
            </button>
            <button
              type="button"
              className="add-mac-card-later"
              onClick={() => close('dismiss')}
            >
              {text.notNow}
            </button>
          </div>
        </section>
      )}
      {/* Stays mounted once the card closes itself, so the sheet it opened stays open. */}
      <AddAnotherMacSheet open={sheet} onOpenChange={setSheet} />
    </>
  );
}
