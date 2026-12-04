'use client';
import { useEffect, useRef, useState } from 'react';

type NativeWindow = Window & {
  webkit?: {
    messageHandlers?: {
      bloomDiagnostics?: { postMessage: (value: unknown) => void };
    };
  };
};

/** Save a CSV the Mac built (`{csv, filename, rows}` from a /api/... export route) through the
 * Mac Save panel, or as a download in a browser. Nothing is uploaded; `message` says how it went.
 * The same path as Help › Export my data (export-data.tsx). */
export function useSaveCsv() {
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState('');
  const saveId = useRef<string | null>(null);
  useEffect(() => {
    function saved(event: Event) {
      const detail = (event as CustomEvent).detail;
      if (!detail || detail.requestId !== saveId.current) return;
      saveId.current = null;
      setBusy(false);
      setMessage(
        detail.status === 'saved'
          ? 'Saved. Nothing was uploaded.'
          : detail.status === 'cancelled'
            ? 'Save cancelled.'
            : 'Could not save the file. Try again.',
      );
    }
    window.addEventListener('bloom-diagnostics-saved', saved);
    return () => window.removeEventListener('bloom-diagnostics-saved', saved);
  }, []);
  async function save(url: string, empty: string) {
    setBusy(true);
    setMessage('');
    try {
      const response = await fetch(url, { cache: 'no-store' });
      if (!response.ok) throw new Error('export failed');
      const { csv, filename, rows } = (await response.json()) as {
        csv: string;
        filename: string;
        rows: number;
      };
      if (!rows) {
        setMessage(empty);
        setBusy(false);
        return;
      }
      const bridge = (window as NativeWindow).webkit?.messageHandlers
        ?.bloomDiagnostics;
      if (bridge) {
        saveId.current = crypto.randomUUID();
        bridge.postMessage({
          action: 'save',
          format: 'csv',
          requestId: saveId.current,
          filename,
          content: csv,
        });
        return;
      }
      const href = URL.createObjectURL(new Blob([csv], { type: 'text/csv' }));
      const anchor = document.createElement('a');
      anchor.href = href;
      anchor.download = filename;
      document.body.appendChild(anchor);
      anchor.click();
      anchor.remove();
      setTimeout(() => URL.revokeObjectURL(href), 30000);
      setMessage('Download requested. Nothing was uploaded.');
      setBusy(false);
    } catch {
      setMessage('Could not export. Try again.');
      setBusy(false);
    }
  }
  return { busy, message, save };
}
