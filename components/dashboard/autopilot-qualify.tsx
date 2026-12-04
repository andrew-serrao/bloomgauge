'use client';
import { Fragment, useEffect, useState } from 'react';
import {
  checkLabel,
  checkState,
  qualifyFromReply,
  qualifyHeadline,
  qualifyInfo,
  type QualifyView,
} from '@/lib/autopilot-qualify';
import { startChartPolling } from '@/lib/chart-polling';
import { sharedGet } from '@/lib/shared-get';
import { usePageVisible } from '@/lib/use-page-visibility';
import { useScreenActive } from './app-navigation';
import { InfoTip } from './info-tip';

const EARNINGS = '/api/autopilot/earnings';
const MARK = { met: '✓', 'not met': '✗', 'not known yet': '?' } as const;

/** Autopilot floor today (native/autopilot_qualify.py): the headline, one line with the four
 * checks, Darkbloom's rules behind one ⓘ. Renders nothing without a reading. Read only. */
export function AutopilotQualify({ value }: { value: QualifyView | null }) {
  if (!value) return null;
  return (
    <section className="autopilot-qualify" aria-label="Autopilot floor today">
      <dl className="manager-facts">
        <div>
          <dt>
            Floor today
            <InfoTip label="About the Autopilot floor" className="align-start">
              {qualifyInfo(value).map((line) => (
                <p key={line}>{line}</p>
              ))}
            </InfoTip>
          </dt>
          <dd>
            <strong>{qualifyHeadline(value)}</strong>
            <small>
              {value.checks.map((c, i) => {
                const state = checkState(c);
                return (
                  <Fragment key={c.key}>
                    {i > 0 && ' · '}
                    <span title={state}>
                      <span aria-hidden="true">{MARK[state]} </span>
                      {checkLabel(c, value)}
                      <span className="sr-only">: {state}</span>
                    </span>
                  </Fragment>
                );
              })}
            </small>
          </dd>
        </div>
      </dl>
    </section>
  );
}

/** The same, reading GET /api/autopilot/earnings itself (shares AutopilotEarnings' request
 * through sharedGet). A build without `qualify` answers without it: nothing shows. */
export function AutopilotQualifyLive() {
  const active = useScreenActive();
  const visible = usePageVisible();
  const [value, setValue] = useState<QualifyView | null>(null);

  useEffect(() => {
    if (!active || !visible) return;
    return startChartPolling({
      issueContext: 'models',
      intervalMs: 60000,
      retryMs: 5000,
      load: (signal) => sharedGet(EARNINGS, 30000, signal),
      onValue: (reply) => setValue(qualifyFromReply(reply)),
      onError: () => {}, // a build without the endpoint answers 404: nothing to show
    });
  }, [active, visible]);

  return <AutopilotQualify value={value} />;
}
