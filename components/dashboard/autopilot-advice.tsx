'use client';
import { useEffect, useState } from 'react';
import { startChartPolling } from '@/lib/chart-polling';
import {
  ADVICE_PATH,
  adviceGroups,
  adviceIntro,
  factLine,
  notOfferedLine,
  previewLine,
  readAdvice,
  showAdvice,
  type AdviceRow,
  type AdviceView,
} from '@/lib/autopilot-advice';
import { sharedGet } from '@/lib/shared-get';
import { usePageVisible } from '@/lib/use-page-visibility';
import { useScreenActive } from './app-navigation';

const LIST = {
  listStyle: 'none',
  padding: 0,
  margin: '8px 0',
  display: 'grid',
  gap: 8,
} as const;

function Rows({ rows }: { rows: AdviceRow[] }) {
  return (
    <ul style={LIST}>
      {rows.map((row) => (
        <li key={row.model} className="small" data-verdict={row.verdict}>
          <strong>{row.name}</strong>
          <span className="muted"> · {factLine(row)}</span>
        </li>
      ))}
    </ul>
  );
}

/** What each downloaded model pays on this Mac under Darkbloom Autopilot
 * (native/autopilot_advice.py), for the Autopilot card to mount. Information only: once Darkbloom
 * turns Autopilot on it can choose any downloaded model (while it tests, the Mac serves only the
 * models you chose, Darkbloom 0.9.17). Enrolled: the full list;
 * not enrolled on macOS 27: the same facts in two lines under "If you join Darkbloom Autopilot".
 * Renders nothing when there is nothing to say. */
export function AutopilotAdvice() {
  const active = useScreenActive();
  const visible = usePageVisible();
  const [view, setView] = useState<AdviceView | null>(null);

  useEffect(() => {
    if (!active || !visible) return;
    return startChartPolling({
      issueContext: 'models',
      intervalMs: 60000,
      load: (signal) => sharedGet(ADVICE_PATH, 30000, signal),
      onValue: (value) => setView(readAdvice(value)),
      onError: () => {}, // the Autopilot card reports a lost connection
    });
  }, [active, visible]);

  return <AutopilotAdviceView view={view} />;
}

/** The facts for a view already read (AutopilotAdvice reads it once a minute). */
export function AutopilotAdviceView({ view }: { view: AdviceView | null }) {
  if (!showAdvice(view)) return null;
  const { here, download } = adviceGroups(view);
  const notOffered = notOfferedLine(view);

  if (view.preview)
    return (
      <div className="autopilot-advice" data-preview="true">
        <p className="small">
          <strong>If you join Darkbloom Autopilot</strong>
        </p>
        <p className="small muted">
          {adviceIntro(view)} {previewLine(view)}
        </p>
        <details>
          <summary className="small muted">Why</summary>
          <Rows rows={here} />
          {view.sharingNote && (
            <p className="small muted">{view.sharingNote}</p>
          )}
        </details>
        <p className="small muted">{view.limitNote}</p>
      </div>
    );

  return (
    <div className="autopilot-advice">
      <p className="small">
        <strong>Models Autopilot can choose</strong>
      </p>
      <p className="small muted">{adviceIntro(view)}</p>
      <Rows rows={here} />
      <p className="small muted">{view.limitNote}</p>
      {download.length > 0 && (
        <>
          <p className="small">
            <strong>Not on this Mac</strong>
          </p>
          <Rows rows={download} />
        </>
      )}
      {notOffered && <p className="small muted">{notOffered}</p>}
      {view.sharingNote && <p className="small muted">{view.sharingNote}</p>}
    </div>
  );
}
