import test from 'node:test';
import assert from 'node:assert/strict';
import {
  networkOutage,
  networkRecovered,
  outageMessage,
  outageDetail,
  recoveredMessage,
  sinceLabel,
  duration,
  cellLabel,
} from './network-health.ts';

const outage = {
  since: 1790000000,
  scope: 'network',
  key: null,
  dropPct: 61.6,
  detail: 'Macs ready to serve: 1,322 before, 508 at the lowest.',
  signal: 'warm',
};
const at = () => '14:48';
const NOW = 1790000000 + 600; // the same day, 10 minutes in

test('the banner names the time, the share of Macs and that nothing is wrong here', () => {
  const o = networkOutage({ status: 'outage', outage });
  assert.equal(
    outageMessage(o, at, undefined, NOW),
    'Darkbloom network problem since 14:48 · 62% of Macs not getting work. Not your Mac.',
  );
  assert.equal(
    outageMessage(
      networkOutage({ outage: { ...outage, signal: 'api', dropPct: 100 } }),
      at,
      undefined,
      NOW,
    ),
    'Darkbloom network problem since 14:48 · Darkbloom servers down. Not your Mac.',
  );
  assert.equal(
    outageMessage(
      networkOutage({
        outage: {
          ...outage,
          scope: 'model',
          key: 'gemma-4-26b-qat-4bit',
          signal: 'model',
        },
      }),
      at,
      (m) => m.split('-').slice(0, 2).join('-'),
      NOW,
    ),
    'Darkbloom network problem since 14:48 · 62% of Macs serving gemma-4 not getting work. Not your Mac.',
  );
  assert.equal(
    outageMessage(
      networkOutage({ outage: { ...outage, scope: 'cell', key: 'M5 Pro|48' } }),
      at,
      undefined,
      NOW,
    ),
    'Darkbloom network problem since 14:48 · 62% of M5 Pro 48 GB Macs not getting work. Not your Mac.',
  );
});

test('no outage, or a malformed one, shows no banner', () => {
  assert.equal(networkOutage({ status: 'ok', outage: null }), null);
  assert.equal(networkOutage(null), null);
  assert.equal(networkOutage({ outage: { ...outage, since: 'x' } }), null);
  assert.equal(networkOutage({ outage: { ...outage, dropPct: 140 } }), null);
  assert.equal(networkOutage({ outage: { ...outage, scope: 'planet' } }), null);
  assert.equal(
    networkOutage({ outage: { ...outage, scope: 'model', key: null } }),
    null,
  );
  assert.equal(
    networkOutage({ outage: { ...outage, signal: 'other' } }).signal,
    null,
  );
});

test('the banner says nothing about what BloomGauge holds (58 copy cut)', async () => {
  const lib = await import('./network-health.ts');
  assert.equal('outageEffect' in lib, false);
});

test('cell labels', () => {
  assert.equal(cellLabel('M5 Pro|48'), 'M5 Pro 48 GB');
  assert.equal(cellLabel('M4|24'), 'M4 24 GB');
  assert.equal(cellLabel('odd'), 'odd');
});

test('1.60: the share missing now, and recovering once most are back', () => {
  const live = { ...outage, before: 1182, lowest: 116, current: 590 };
  assert.equal(
    outageMessage(networkOutage({ outage: live }), at, undefined, NOW),
    'Darkbloom network problem since 14:48 · 50% of Macs not getting work. Not your Mac.',
  );
  assert.equal(
    outageMessage(
      networkOutage({ outage: { ...live, current: 1150 } }),
      at,
      undefined,
      NOW,
    ),
    'Darkbloom network problem since 14:48 · recovering, 97% of Macs back. Not your Mac.',
  );
  // No count now (stale or not sent): the worst share, as before.
  assert.match(
    outageMessage(networkOutage({ outage: { ...live, current: null } }), at, undefined, NOW),
    /62% of Macs not getting work/,
  );
});

test('1.60: the detail line has the counts, how long and this Mac', () => {
  const live = { ...outage, before: 1182, lowest: 116, current: 1150 };
  assert.equal(
    outageDetail(networkOutage({ outage: { ...live, macWorking: true } }), NOW + 3000),
    'Macs ready to serve: 1,150 now, 1,182 before, 116 at the lowest · 1 h so far. Your Mac is still getting work.',
  );
  // Not working, or unknown: nothing said about this Mac (no false alarm).
  assert.equal(
    outageDetail(networkOutage({ outage: { ...live, current: null, macWorking: false } }), NOW),
    'Macs ready to serve: 1,182 before, 116 at the lowest · 10 min so far.',
  );
  // An older collector without counts: its own sentence.
  assert.equal(
    outageDetail(networkOutage({ outage }), NOW),
    'Macs ready to serve: 1,322 before, 508 at the lowest · 10 min so far.',
  );
  assert.equal(networkOutage({ outage }).macWorking, null);
});

test('1.60: an old start says which day', () => {
  const since = new Date(2026, 9, 12, 18, 15).getTime() / 1000;
  const time = () => '18:15';
  assert.equal(sinceLabel(since, since + 600, time), '18:15');
  assert.equal(
    sinceLabel(since, new Date(2026, 9, 13, 10, 36).getTime() / 1000, time),
    'yesterday 18:15',
  );
  assert.match(
    sinceLabel(since, new Date(2026, 9, 15, 9).getTime() / 1000, time),
    /^\S+ 18:15$/,
  );
});

test('1.60: recovered, for a while after, and never alongside an outage', () => {
  const r = { since: 1790000000, end: 1790000000 + 27 * 60, scope: 'network', key: null };
  assert.equal(
    recoveredMessage(networkRecovered({ outage: null, recovered: r }), at, r.end + 60),
    'Darkbloom network problem over · 14:48 to 14:48 (27 min).',
  );
  assert.equal(networkRecovered({ outage, recovered: r }), null);
  assert.equal(networkRecovered({ recovered: { ...r, end: r.since - 1 } }), null);
  assert.equal(networkRecovered({ recovered: null }), null);
  assert.equal(duration(59), 'under 1 min');
  assert.equal(duration(2 * 3600 + 600), '2 h 10 min');
});
