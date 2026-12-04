'use client';
import { useEffect, useState } from 'react';
import { ChevronLeft } from 'lucide-react';
import { PhoneAccess } from './phone-access';
import { AppearanceSetting } from './theme-toggle';
import { TemperatureSetting } from './temperature-setting';
import { PrivacySettings } from './privacy-settings';
import {
  useAppNavigation,
  useRequestedSection,
  useScreenActive,
} from './app-navigation';
import { BrowserViewSetting } from './browser-view';
import { AgentAccessSetting } from './agent-access';
import { NotificationSettings } from './notification-settings';
import { ViewSetting } from './view-setting';
import { ActionRow, NavRow, StdCard, StdRows } from './std-rows';
import { BROWSER_VIEW } from '@/lib/browser-view';
import { useViewMode } from '@/lib/view-mode-store';
import { requestLayoutEdit } from '@/lib/dashboard-layout';
import './settings.css';

/** Phone access is on or off, for its row: a light read of /api/remote, which PhoneAccess
 * itself polls once opened. null until known. */
function usePhoneAccessOn(): boolean | null {
  const active = useScreenActive();
  const [on, setOn] = useState<boolean | null>(null);
  useEffect(() => {
    if (!active) return;
    const control = new AbortController();
    fetch('/api/remote', { cache: 'no-store', signal: control.signal })
      .then((response) => (response.ok ? response.json() : null))
      .then((value: unknown) => {
        if (value && typeof value === 'object' && 'enabled' in value)
          setOn(value.enabled === true);
      })
      .catch(() => {
        /* The row still opens Phone access, which says what's wrong. */
      });
    return () => control.abort();
  }, [active]);
  return on;
}

/** More › Settings (redesign pass 2, spec §4): one General card of rows in this order: View,
 * Appearance, My Macs layout (#layout, Full only: Andrew keeps the layout editor for 1.62),
 * Notifications (a fold, moved from Control › Now: #notifications), Phone access (one row that
 * opens its steps and QR code: #phone) and the share link (#browser-view, View from any
 * browser: lib/browser-view.ts BROWSER_VIEW) and #agent-access (lib/agent-access.ts); then
 * #privacy, every data switch in one place
 * (lib/privacy.ts); then Temperature. No Autopilot row (Control's Models card has it). */
export function SettingsScreen() {
  const { navigate } = useAppNavigation();
  const mode = useViewMode();
  const active = useScreenActive();
  const phoneOn = usePhoneAccessOn();
  // settings#phone (the setup card, the phone offer, the old `access` id) opens the steps.
  const askedPhone = useRequestedSection('phone');
  const [page, setPage] = useState<'settings' | 'phone'>('settings');
  useEffect(() => {
    if (askedPhone) setPage('phone');
  }, [askedPhone]);
  // Leaving the screen closes the steps: Settings opens on its list next time.
  useEffect(() => {
    if (!active) setPage('settings');
  }, [active]);
  if (page === 'phone')
    return (
      <>
        <button
          type="button"
          className="text-link settings-back"
          onClick={() => setPage('settings')}
        >
          <ChevronLeft size={16} aria-hidden="true" />
          Settings
        </button>
        <section id="phone" className="screen-section">
          <PhoneAccess />
        </section>
      </>
    );
  return (
    <>
      <StdCard title="General" className="settings-panel">
        <StdRows>
          <ViewSetting />
          <AppearanceSetting />
          {/* The cards live on the Full home; Simple has none to arrange. */}
          {mode === 'full' && (
            <ActionRow
              id="layout"
              label="Overview layout"
              line="Move, resize, add or hide the cards."
              action="Edit layout"
              onAction={() => {
                // EarningsLayout (mounted under My Macs) starts editing on this event.
                requestLayoutEdit();
                navigate('overview');
              }}
            />
          )}
          <NotificationSettings />
          <NavRow
            label="Phone access"
            line={phoneOn == null ? undefined : phoneOn ? 'On' : 'Off'}
            onClick={() => setPage('phone')}
          />
          {/* Hidden unless this build has it (BROWSER_VIEW, and the Mac's own answer:
              native/browser_view.py available()). */}
          {BROWSER_VIEW && <BrowserViewSetting />}
          {/* The Mac only: the phone gets no answer (native/agent_access.py). */}
          <AgentAccessSetting />
        </StdRows>
      </StdCard>
      <section className="screen-section">
        <PrivacySettings />
      </section>
      <StdCard title="Units" className="settings-panel">
        <StdRows>
          <TemperatureSetting />
        </StdRows>
      </StdCard>
    </>
  );
}
