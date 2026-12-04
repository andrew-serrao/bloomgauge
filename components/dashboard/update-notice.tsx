'use client';
import { useEffect, useState, type ReactNode } from 'react';
import { useOverviewCard } from '@/lib/overview-cards';
import {
  locationNotice,
  validUpdateStatus,
  type AppLocation,
} from '@/lib/update-status';

type NativeWindow = Window & {
  webkit?: {
    messageHandlers?: {
      bloomUpdates?: { postMessage: (value: unknown) => void };
    };
  };
};

/** Why BloomGauge can't (or may not) update itself from where it runs, and the steps to move
 * it into Applications (lib/update-status.ts locationNotice). Nothing in Applications. */
export function LocationSteps({
  location,
  children,
}: {
  location: AppLocation | undefined;
  children?: ReactNode;
}) {
  const notice = locationNotice(location);
  if (!notice) return null;
  return (
    <div className="app-location" role="status">
      <strong>{notice.title}</strong>
      <p>{notice.reason}</p>
      <ol>
        {notice.steps.map((step) => (
          <li key={step}>{step}</li>
        ))}
      </ol>
      {children}
    </div>
  );
}

// Hide keeps Overview's notice closed until the dashboard reloads (the App updates panel in
// Help still shows it, and so does the menu bar menu).
let hidden = false;

/** Where the app runs from, asked of the Mac app once (undefined in a browser, in an older
 * app, or while the answer is on its way). */
export function useAppLocation() {
  const [location, setLocation] = useState<AppLocation>();
  useEffect(() => {
    const handler = (window as NativeWindow).webkit?.messageHandlers
      ?.bloomUpdates;
    if (!handler) return;
    const requestId = crypto.randomUUID();
    const receive = (event: Event) => {
      const value = (event as CustomEvent).detail;
      if (
        !validUpdateStatus(value) ||
        (value.requestId !== null && value.requestId !== requestId)
      )
        return;
      setLocation(value.available ? value.location : undefined);
    };
    window.addEventListener('bloom-updates-status', receive);
    try {
      handler.postMessage({ action: 'status', requestId });
    } catch {
      /* The App updates panel and the menu bar menu say it too. */
    }
    return () => window.removeEventListener('bloom-updates-status', receive);
  }, []);
  return location;
}

/** Overview: the same notice while the Mac app runs from outside Applications. Only in the
 * Mac app (the phone page has no update bridge); it asks the app once and hears its changes. */
export function AppLocationNotice() {
  const location = useAppLocation();
  const [closed, setClosed] = useState(hidden);
  const shown = !closed && !!locationNotice(location);
  useOverviewCard('app-location', shown);
  if (!shown) return null;
  return (
    <LocationSteps location={location}>
      <button
        type="button"
        className="small-button"
        onClick={() => {
          hidden = true;
          setClosed(true);
        }}
      >
        Hide for now
      </button>
    </LocationSteps>
  );
}
