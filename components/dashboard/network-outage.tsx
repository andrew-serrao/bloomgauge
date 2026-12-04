'use client';
import {
  networkOutage,
  networkRecovered,
  outageDetail,
  outageMessage,
  recoveredMessage,
} from '@/lib/network-health';
import { useOverviewCard } from '@/lib/overview-cards';
import { shortModel } from './shared';

/**
 * "It's not you": shown on Overview (Mac and phone) while Darkbloom's network is down
 * (native/network_health.py). BloomGauge waits instead of restarting (and, unless only
 * one model is affected, switching), and automatic problem reports pause, until it recovers.
 * 1.60: the counts now, how long so far, whether this Mac still works, and for 15 minutes
 * after, that it is over. Blips under 5 minutes and anything past every signal's limit stay
 * off it (network_health.py BANNER_*).
 */
export function NetworkOutageBanner({ health }: { health: unknown }) {
  const outage = networkOutage(health);
  const recovered = outage ? null : networkRecovered(health);
  useOverviewCard('network-outage', !!(outage || recovered));
  if (!outage && !recovered) return null;
  return (
    <div
      className={recovered ? 'network-outage is-recovered' : 'network-outage'}
      role="status"
    >
      {outage ? (
        <>
          <strong>{outageMessage(outage, undefined, shortModel)}</strong>
          <small>{outageDetail(outage)}</small>
        </>
      ) : (
        recovered && <strong>{recoveredMessage(recovered)}</strong>
      )}
    </div>
  );
}
