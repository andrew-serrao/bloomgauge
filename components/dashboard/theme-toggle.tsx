'use client';
import { useEffect, useSyncExternalStore } from 'react';
import { Monitor, Moon, Sun } from 'lucide-react';
import {
  THEME_LABELS,
  THEME_PREFERENCES,
  applyTheme,
  getThemePreference,
  setThemePreference,
  subscribeThemePreference,
  type ThemePreference,
} from '@/lib/theme';

const icons = { system: Monitor, light: Sun, dark: Moon } as const;

export function useThemePreference(): ThemePreference {
  return useSyncExternalStore(
    subscribeThemePreference,
    getThemePreference,
    () => 'system' as const,
  );
}

/** Re-apply the saved choice once after load: starts following system changes
 * and tells the Mac app which appearance the page uses. The page calls it; the
 * header's theme button that used to is gone (1.62 polish), and the choice is
 * More → Settings → Appearance. */
export function useApplySavedTheme() {
  useEffect(() => {
    applyTheme(getThemePreference());
  }, []);
}

/** The same choice as three buttons, for the More screen. */
export function AppearanceSetting() {
  const preference = useThemePreference();
  return (
    <div className="appearance-setting">
      <div>
        <strong id="appearance-setting-title">Appearance</strong>
        <span>System follows your Mac or phone’s light or dark setting.</span>
      </div>
      <div
        className="appearance-choices"
        role="radiogroup"
        aria-labelledby="appearance-setting-title"
      >
        {THEME_PREFERENCES.map((choice) => {
          const Icon = icons[choice];
          return (
            <button
              key={choice}
              type="button"
              role="radio"
              aria-checked={preference === choice}
              onClick={() => setThemePreference(choice)}
            >
              <Icon size={15} aria-hidden="true" />
              {THEME_LABELS[choice]}
            </button>
          );
        })}
      </div>
    </div>
  );
}
