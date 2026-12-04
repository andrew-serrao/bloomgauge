'use client';
import { useState } from 'react';
import { RefreshCw } from 'lucide-react';
import { SOFTWARE_UPDATE_URL } from '@/lib/setup-requirements';
import {
  loginItemNote,
  sendSetup,
  setupBridge,
  type SetupReply,
} from '@/lib/setup-bridge';

/** "Open Software Update" (Andrew, Sep 30: Macs below macOS 27 update first, no
 * device-management profile). In the app, Open at Login goes on first, so BloomGauge opens
 * again after the restart. `tone`: 'inline' under setup's macOS check (with its reason),
 * 'primary' as setup's main button, 'card' in the Darkbloom setup card. `onPress`: the setup
 * screen's own note of the press (anonymous setup counts), before anything else. */
export function SoftwareUpdate({
  tone = 'inline',
  required = false,
  onPress,
  lead = true,
}: {
  tone?: 'inline' | 'primary' | 'card';
  required?: boolean;
  onPress?: () => void;
  /** 'inline': the line above the button (false where it would only repeat the button). */
  lead?: boolean;
}) {
  const [busy, setBusy] = useState(false),
    [reply, setReply] = useState<SetupReply | null>(null),
    [failed, setFailed] = useState(false);
  const app = !!setupBridge();
  const note = reply
    ? reply.openAtLogin === 'preview'
      ? 'Setup preview: nothing was changed or opened.'
      : [
          reply.opened
            ? 'Software Update is open. BloomGauge opens again after the restart.'
            : 'Open System Settings → General → Software Update.',
          reply.openAtLogin === 'on' ? '' : loginItemNote(reply.openAtLogin),
        ]
          .filter(Boolean)
          .join(' ')
    : failed
      ? 'BloomGauge didn’t answer. Open System Settings → General → Software Update.'
      : '';
  const button = tone === 'primary' ? 'setup-primary' : 'secondary-button';
  return (
    <div
      className={`setup-update setup-update-${tone} ${required ? 'required' : ''}`}
    >
      {tone === 'inline' && lead && (
        <p>
          {app
            ? 'BloomGauge turns on Open at Login first, so it opens again after the restart.'
            : 'Update from System Settings → General → Software Update.'}
        </p>
      )}
      {app ? (
        <button
          type="button"
          className={button}
          disabled={busy}
          onClick={async () => {
            onPress?.();
            setBusy(true);
            setFailed(false);
            const answer = await sendSetup('software-update');
            setReply(answer);
            setFailed(!answer);
            setBusy(false);
          }}
        >
          <RefreshCw size={15} /> Open Software Update
        </button>
      ) : (
        <a className={button} href={SOFTWARE_UPDATE_URL} onClick={onPress}>
          <RefreshCw size={15} /> Open Software Update
        </a>
      )}
      {note && (
        <p className="footnote" role="status">
          {note}
        </p>
      )}
    </div>
  );
}
