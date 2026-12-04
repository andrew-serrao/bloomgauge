'use client';
// "Set up on your phone" (1.62): the last step of first-launch setup, the small button in the
// header beside the status bubble, and the sheet it opens. Two ways: the private browser link (browser-view.tsx has its
// Settings row; read-only, nothing to install) and Tailscale (phone-access.tsx, the full app).
// Words and rules: lib/phone-setup.ts. Only the Mac's window can set up.
import './phone-setup.css';
import { useRef, useState } from 'react';
import { ArrowRight, Check, Copy, Smartphone } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Dialog, DialogContent, DialogTitle } from '@/components/ui/dialog';
import { Input } from '@/components/ui/input';
import { BROWSER_VIEW_QR_PATH, PAGE_BASE } from '@/lib/browser-view';
import {
  PHONE_SETTINGS_TARGET,
  phoneButtonKind,
  phoneSetupText as text,
} from '@/lib/phone-setup';
import {
  hidePhoneButton,
  turnOnBrowserView,
  usePhoneFacts,
  usePhoneSetupState,
} from '@/lib/phone-setup-store';
import { usePageVisible } from '@/lib/use-page-visibility';
import { useAppNavigation } from './app-navigation';

/** What a setup preview shows in place of a link: nothing is turned on there. */
const EXAMPLE_LINK = `${PAGE_BASE}/v/your-private-link-shows-here`;

function Options({
  linkAvailable,
  short,
  tailscale = true,
}: {
  linkAvailable: boolean;
  short: boolean;
  /** False when Tailscale is already on: only the link is offered. */
  tailscale?: boolean;
}) {
  return (
    <ul
      className="phone-setup-options"
      aria-label="Ways to see BloomGauge on your phone"
    >
      {linkAvailable && (
        <li>
          <strong>
            {text.linkTitle}
            <span className="phone-setup-tag">{text.linkTag}</span>
          </strong>
          <span>{short ? text.linkWhyShort : text.linkWhy}</span>
        </li>
      )}
      {tailscale && (
        <li>
          <strong>{text.tailscaleTitle}</strong>
          <span>{short ? text.tailscaleWhyShort : text.tailscaleWhy}</span>
        </li>
      )}
    </ul>
  );
}

/** The link just made: QR code, the link with Copy, and the privacy line. */
function LinkPanel({
  link,
  preview,
  onDone,
}: {
  link: string;
  preview: boolean;
  onDone: () => void;
}) {
  const [copied, setCopied] = useState(false);
  const [message, setMessage] = useState('');
  const [qrFailed, setQrFailed] = useState(false);
  const box = useRef<HTMLInputElement>(null);
  async function copy() {
    try {
      await navigator.clipboard.writeText(link);
      setCopied(true);
      setMessage('');
      setTimeout(() => setCopied(false), 2500);
    } catch {
      box.current?.focus();
      box.current?.select();
      setMessage('The link is selected. Copy it from the box.');
    }
  }
  return (
    <>
      <div className="phone-setup-link">
        {!preview && !qrFailed && (
          <img
            className="phone-setup-qr"
            src={BROWSER_VIEW_QR_PATH}
            alt="QR code for your private link"
            width={112}
            height={112}
            onError={() => setQrFailed(true)}
          />
        )}
        <p>{preview || qrFailed ? text.linkHowNoQr : text.linkHow}</p>
      </div>
      <div className="phone-setup-field">
        <Input
          ref={box}
          id="phone-setup-url"
          aria-label="Your private link"
          value={link}
          readOnly
          onFocus={(event) => event.target.select()}
        />
        <Button variant="outline" onClick={() => void copy()}>
          {copied ? <Check /> : <Copy />}
          {copied ? 'Copied' : 'Copy'}
        </Button>
      </div>
      {message && <output className="phone-setup-note">{message}</output>}
      <p className="phone-setup-warn">
        {preview ? text.previewNote : text.linkWarn}
      </p>
      <div className="phone-setup-actions">
        <button type="button" className="setup-primary" onClick={onDone}>
          {text.done}
          <ArrowRight size={18} />
        </button>
      </div>
    </>
  );
}

/** Turns the link on (or, in a setup preview, only pretends) and keeps the answer. */
function useMakeLink(preview: boolean, onMade?: () => void) {
  const [link, setLink] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  async function make() {
    if (busy) return;
    setBusy(true);
    setError('');
    try {
      setLink(preview ? EXAMPLE_LINK : await turnOnBrowserView());
      onMade?.();
    } catch (e) {
      setError(e instanceof Error ? e.message : text.failed);
    } finally {
      setBusy(false);
    }
  }
  return { link, busy, error, make };
}

/** Where "Use Tailscale instead" lands once setup is over: More › Settings › Phone access. */
function rememberPhoneSettings() {
  try {
    sessionStorage.setItem('bloom-screen', PHONE_SETTINGS_TARGET);
  } catch {
    /* Optional: the dashboard opens on Overview, where the button is. */
  }
}

/**
 * The last step of first-launch setup (first-launch.tsx, right after BloomGauge's own setup):
 * recommended, one tap to skip. `linkAvailable`: this build has the private link. `preview`: a
 * setup preview, which turns nothing on.
 */
export function PhoneSetupStep({
  preview,
  linkAvailable,
  onClose,
}: {
  preview: boolean;
  linkAvailable: boolean;
  onClose: () => void;
}) {
  const made = useMakeLink(preview);
  if (made.link)
    return (
      <>
        <div className="eyebrow">{text.linkEyebrow}</div>
        <h1>{text.linkHeading}</h1>
        <LinkPanel link={made.link} preview={preview} onDone={onClose} />
      </>
    );
  return (
    <>
      <div className="eyebrow">{text.eyebrow}</div>
      <h1>{text.title}</h1>
      <p>{text.body}</p>
      <Options linkAvailable={linkAvailable} short={false} />
      <div className="phone-setup-actions">
        <button
          type="button"
          className="phone-setup-secondary"
          disabled={made.busy}
          onClick={onClose}
        >
          {text.skip}
        </button>
        <button
          type="button"
          className="phone-setup-secondary"
          disabled={made.busy}
          onClick={() => {
            rememberPhoneSettings();
            onClose();
          }}
        >
          {text.tailscaleInstead}
        </button>
        {linkAvailable && (
          <button
            type="button"
            className="setup-primary"
            disabled={made.busy}
            onClick={() => void made.make()}
          >
            {made.busy ? text.working : text.setUpLink}
            <ArrowRight size={18} />
          </button>
        )}
      </div>
      {made.error && (
        <p className="phone-setup-error" role="alert">
          {made.error}
        </p>
      )}
      <p className="phone-setup-note">{text.stepNote}</p>
    </>
  );
}

function PhoneSetupSheet({
  open,
  linkAvailable,
  tailscaleOn,
  onMade,
  onOpenChange,
}: {
  open: boolean;
  linkAvailable: boolean;
  tailscaleOn: boolean;
  onMade: () => void;
  onOpenChange: (open: boolean) => void;
}) {
  const { navigate } = useAppNavigation();
  const made = useMakeLink(false, onMade);
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="support-report-dialog phone-setup-sheet">
        <DialogTitle>{text.sheetTitle}</DialogTitle>
        {made.link ? (
          <LinkPanel
            link={made.link}
            preview={false}
            onDone={() => onOpenChange(false)}
          />
        ) : (
          <>
            <Options
              linkAvailable={linkAvailable}
              short
              tailscale={!tailscaleOn}
            />
            <div className="phone-setup-actions">
              {linkAvailable && (
                <button
                  type="button"
                  className="setup-primary"
                  disabled={made.busy}
                  onClick={() => void made.make()}
                >
                  {made.busy ? text.working : text.setUpLink}
                  <ArrowRight size={18} />
                </button>
              )}
              {!tailscaleOn && (
                <button
                  type="button"
                  className="phone-setup-secondary"
                  disabled={made.busy}
                  onClick={() => {
                    onOpenChange(false);
                    navigate(PHONE_SETTINGS_TARGET);
                  }}
                >
                  {text.tailscaleInstead}
                </button>
              )}
            </div>
            {made.error && (
              <p className="phone-setup-error" role="alert">
                {made.error}
              </p>
            )}
            <p className="phone-setup-hide">
              Not now?{' '}
              <button
                type="button"
                className="text-link"
                onClick={() => {
                  hidePhoneButton();
                  onOpenChange(false);
                }}
              >
                {text.hide}
              </button>{' '}
              {text.hideNote}
            </p>
          </>
        )}
      </DialogContent>
    </Dialog>
  );
}

/**
 * The small button in the header, next to the status bubble (app/page.tsx), on every screen: there until the private
 * link or Tailscale is on, or the person hides it; only in the Mac's own window. It reads the
 * Mac about every 5 minutes, and stops once a way is on.
 */
export function PhoneSetupButton() {
  const visible = usePageVisible();
  const state = usePhoneSetupState();
  const [open, setOpen] = useState(false);
  // A way is on (read from the Mac, or just made here): nothing more to ask, so stop reading.
  const [madeHere, setMadeHere] = useState(false);
  const facts = usePhoneFacts(visible && !madeHere, 300_000, true);
  const kind = madeHere ? null : phoneButtonKind(facts, state);
  const wanted = kind !== null;
  // The label follows the state; it holds while the sheet is open so it does not flip under it.
  const [label, setLabel] = useState<string>(text.button);
  if (kind && label !== (kind === 'link' ? text.linkButton : text.button))
    setLabel(kind === 'link' ? text.linkButton : text.button);
  if (!wanted && !open) return null;
  return (
    <>
      {wanted && (
        <button
          type="button"
          className="phone-setup-button"
          aria-label={label}
          title={label}
          onClick={() => setOpen(true)}
        >
          <Smartphone size={15} aria-hidden="true" />
          <span className="phone-setup-button-label">{label}</span>
        </button>
      )}
      <PhoneSetupSheet
        open={open}
        linkAvailable={!!facts?.browserAvailable}
        tailscaleOn={!!facts?.tailscaleOn}
        onMade={() => setMadeHere(true)}
        onOpenChange={setOpen}
      />
    </>
  );
}
