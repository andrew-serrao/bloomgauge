// Private (Guardian): a type check only, never imported. The parts optional-parts.tsx finds
// with import.meta.glob must match the props it declares for them; the public tree has neither
// the parts nor this check.
import type { Parts } from './optional-parts';
import { PauseOnBattery } from './guardian-battery-pause';
import { KeepEarning } from './guardian-keep-earning';
import { KeepModelLoaded } from './guardian-keep-loaded';
import { OfflineNoticesRow, OutsideAlarm } from './guardian-outside-alarm';
import {
  GuardianCallout,
  GuardianReliability,
  GuardianWhy,
} from './guardian-why';

export const guardianParts = {
  KeepEarning,
  KeepModelLoaded,
  PauseOnBattery,
  GuardianCallout,
  GuardianReliability,
  GuardianWhy,
  OutsideAlarm,
  OfflineNoticesRow,
} satisfies Parts;
