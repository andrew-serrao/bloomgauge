'use client';
import { useSyncExternalStore } from 'react';
import {
  TEMPERATURE_LABELS,
  TEMPERATURE_PREFERENCES,
  autoTemperatureUnit,
  getTemperaturePreference,
  getTemperatureUnit,
  setTemperaturePreference,
  subscribeTemperaturePreference,
  temperatureChoiceLabel,
  type TemperaturePreference,
  type TemperatureUnit,
} from '@/lib/temperature';
import { countFeature } from '@/lib/feature-counts';

export function useTemperaturePreference(): TemperaturePreference {
  return useSyncExternalStore(
    subscribeTemperaturePreference,
    getTemperaturePreference,
    () => 'auto' as const,
  );
}

/** The unit every temperature on screen uses: the saved choice, or Auto's. */
export function useTemperatureUnit(): TemperatureUnit {
  return useSyncExternalStore(
    subscribeTemperaturePreference,
    getTemperatureUnit,
    () => 'F' as const,
  );
}

/** Auto / °C / °F on the More screen, under Appearance. */
export function TemperatureSetting() {
  const preference = useTemperaturePreference();
  const auto = useSyncExternalStore(
    subscribeTemperaturePreference,
    autoTemperatureUnit,
    () => 'F' as const,
  );
  return (
    <div className="appearance-setting">
      <div>
        <strong id="temperature-setting-title">Temperature</strong>
      </div>
      <div
        className="appearance-choices"
        role="radiogroup"
        aria-labelledby="temperature-setting-title"
      >
        {TEMPERATURE_PREFERENCES.map((choice) => (
          <button
            key={choice}
            type="button"
            role="radio"
            aria-checked={preference === choice}
            // Pass 3: the button says "Auto"; its unit is in its name and on hover.
            aria-label={temperatureChoiceLabel(choice, auto)}
            title={
              choice === 'auto'
                ? temperatureChoiceLabel(choice, auto)
                : undefined
            }
            onClick={() => {
              if (choice !== preference)
                countFeature('action.temperature_unit_changed');
              setTemperaturePreference(choice);
            }}
          >
            {TEMPERATURE_LABELS[choice]}
          </button>
        ))}
      </div>
    </div>
  );
}
