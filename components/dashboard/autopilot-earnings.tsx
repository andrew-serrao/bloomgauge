'use client';
import { useEffect, useState } from 'react';
import {
  darkbloomFloor,
  floorDetail,
  floorHeadline,
  floorInfo,
  readAutopilotEarnings,
  showsEarnings,
  type AutopilotEarningsView,
} from '@/lib/autopilot-earnings';
import { startChartPolling } from '@/lib/chart-polling';
import { sharedGet } from '@/lib/shared-get';
import { usePageVisible } from '@/lib/use-page-visibility';
import { useScreenActive } from './app-navigation';
import { InfoTip } from './info-tip';

const EARNINGS = '/api/autopilot/earnings';

/** Darkbloom's floor on an enrolled Mac's Autopilot notice (native/autopilot_compare.py,
 * native/autopilot_floor.py). Renders nothing for a Mac not in Autopilot, before BloomGauge has
 * its joining snapshot, without a floor, or in a build without the endpoint. Read only: no
 * controls. 1.62 polish 18: the since-joining and Autopilot vs Manager rows were on the
 * enrolled Autopilot card, which never showed, and went with it. */
export function AutopilotEarnings() {
  const active = useScreenActive();
  const visible = usePageVisible();
  const [view, setView] = useState<AutopilotEarningsView | null>(null);

  useEffect(() => {
    if (!active || !visible) return;
    return startChartPolling({
      issueContext: 'models',
      intervalMs: 60000,
      retryMs: 5000,
      load: (signal) => sharedGet(EARNINGS, 30000, signal),
      onValue: (value) => setView(readAutopilotEarnings(value)),
      onError: () => {}, // a build without it answers 404: nothing to show
    });
  }, [active, visible]);

  if (!showsEarnings(view)) return null;
  // Beta 58: the Models notice of an enrolled Mac shows only Darkbloom's floor.
  const offer = darkbloomFloor(view.floor, Date.now() / 1000);
  if (!offer) return null;
  return (
    <section className="autopilot-earnings" aria-label="Autopilot earnings">
      <dl className="manager-facts">
        <div>
          <dt>
            Darkbloom’s floor (estimated)
            <InfoTip label="About Darkbloom’s floor">
              {floorInfo(offer, view.exact)}
            </InfoTip>
          </dt>
          <dd>
            <strong>{floorHeadline(offer)}</strong>
            {floorDetail(offer) && <small>{floorDetail(offer)}</small>}
          </dd>
        </div>
      </dl>
    </section>
  );
}
