/// <reference types="vite/client" />
// The app's optional parts: Guardian's cards and screens (components/dashboard/guardian-*.tsx),
// private until Andrew decides, so the public tree doesn't have them. Shared code reaches them
// only through this file. Vite resolves the pattern when it builds: in a tree without those
// files it matches nothing, every part below is null, and the app runs (and type-checks)
// without them. components/dashboard/guardian-parts.ts (private) checks that each part matches
// the props declared here.
import type { ComponentType } from 'react';
import { enableScreen } from './app-navigation';

const found = import.meta.glob<Record<string, unknown>>('./guardian-*.tsx', {
  eager: true,
});

function part<P extends object>(
  file: string,
  name: string,
): ComponentType<P> | null {
  const value = found[`./${file}.tsx`]?.[name];
  return typeof value === 'function' ? (value as ComponentType<P>) : null;
}

export type Parts = {
  /** Control → Now: Keep this Mac earning (G1). */
  KeepEarning: ComponentType<object>;
  /** Control → Now: Keep my model loaded (G2). */
  KeepModelLoaded: ComponentType<object>;
  /** Control → Now: Pause on battery. */
  PauseOnBattery: ComponentType<object>;
  /** Overview: the line under the summary while Darkbloom's verdict isn't "earning" (G8).
   * `serving`: the snapshot's provider.servingNow (a request in flight now). */
  GuardianCallout: ComponentType<{ paused?: boolean; serving?: unknown }>;
  /** Overview: the Reliability card (G8). */
  GuardianReliability: ComponentType<{ paused?: boolean }>;
  /** More → Why not earning? (G8). */
  GuardianWhy: ComponentType<{
    paused?: boolean;
    serving?: unknown;
    settingUp?: boolean;
  }>;
  /** Notifications: the opt-in outside alarm (G7). */
  OutsideAlarm: ComponentType<{ remote?: boolean }>;
  /** More → Settings → Privacy: the Offline notices row, linking to the card above.
   * `onMissing`: the route answered 404 and the row hid itself. */
  OfflineNoticesRow: ComponentType<{ onMissing?: () => void }>;
};

export const KeepEarning = part<object>('guardian-keep-earning', 'KeepEarning');
export const KeepModelLoaded = part<object>(
  'guardian-keep-loaded',
  'KeepModelLoaded',
);
export const PauseOnBattery = part<object>(
  'guardian-battery-pause',
  'PauseOnBattery',
);
export const GuardianCallout = part<{ paused?: boolean; serving?: unknown }>(
  'guardian-why',
  'GuardianCallout',
);
export const GuardianReliability = part<{ paused?: boolean }>(
  'guardian-why',
  'GuardianReliability',
);
export const GuardianWhy = part<{
  paused?: boolean;
  serving?: unknown;
  settingUp?: boolean;
}>('guardian-why', 'GuardianWhy');
export const OutsideAlarm = part<{ remote?: boolean }>(
  'guardian-outside-alarm',
  'OutsideAlarm',
);
export const OfflineNoticesRow = part<{ onMissing?: () => void }>(
  'guardian-outside-alarm',
  'OfflineNoticesRow',
);

// "Why not earning?" is listed and reachable only in a build that has it.
if (GuardianWhy) enableScreen('why');
