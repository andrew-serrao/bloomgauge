'use client';
import { setViewMode, useViewMode } from '@/lib/view-mode-store';
import { viewText, type ViewMode } from '@/lib/view-mode';

const choices: readonly [ViewMode, string][] = [
  ['simple', viewText.simple],
  ['full', viewText.full],
];

/** More › Settings › View (1.63): Simple or Full, any time. Same look as Appearance. */
export function ViewSetting() {
  const mode = useViewMode();
  return (
    <div id="view" className="appearance-setting">
      <div>
        <strong id="view-setting-title">{viewText.title}</strong>
        <span>{viewText.settingsBody}</span>
      </div>
      <div
        className="appearance-choices"
        role="radiogroup"
        aria-labelledby="view-setting-title"
      >
        {choices.map(([id, label]) => (
          <button
            key={id}
            type="button"
            role="radio"
            aria-checked={mode === id}
            onClick={() => setViewMode(id)}
          >
            {label}
          </button>
        ))}
      </div>
    </div>
  );
}
