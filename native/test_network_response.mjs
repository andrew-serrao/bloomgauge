import test from 'node:test';
import assert from 'node:assert/strict';
import { sanitizeNetworkResponse } from '../lib/network-response.ts';

const snapshot = () => ({
  capacity: { status: 'ok', data: { models: [] }, updatedAt: 100 },
  stats: {
    status: 'ok',
    data: { providers: [], request_regions: [] },
    updatedAt: 100,
  },
  totals: { status: 'stale', data: { jobs: 5 }, updatedAt: 50 },
  series: { status: 'ok', data: { window: '24h' }, updatedAt: 100 },
  backfill: { status: 'partial', data: { windows: ['24h'] }, updatedAt: 100 },
});
test('accepts independent valid, stale and partial network feeds', () => {
  const value = snapshot();
  assert.deepEqual(sanitizeNetworkResponse(value), value);
});
test('a malformed optional fleet feed keeps its labeled saved payload and live capacity', () => {
  const previous = snapshot();
  const value = snapshot();
  value.stats = {
    status: 'ok',
    data: { providers: 'invalid' },
    updatedAt: 200,
  };
  value.capacity.updatedAt = 200;
  const result = sanitizeNetworkResponse(value, previous);
  assert.equal(result.capacity.status, 'ok');
  assert.equal(result.capacity.updatedAt, 200);
  assert.equal(result.stats.status, 'stale');
  assert.deepEqual(result.stats.data, previous.stats.data);
  assert.equal(result.stats.updatedAt, 100);
  assert.match(result.stats.error, /incomplete/);
  assert.equal(sanitizeNetworkResponse(value).stats.status, 'error');
});
test('rejects payloads that would crash nested rendering and recovers on the next valid feed', () => {
  assert.throws(() => sanitizeNetworkResponse(null), /incomplete/);
  for (const invalid of [
    { providers: [null] },
    { providers: [{ id: 42 }] },
    { request_flows: [{ from: null, to: {} }] },
    { provider_regions: {} },
  ]) {
    const value = snapshot();
    value.stats.data = invalid;
    const broken = sanitizeNetworkResponse(value);
    assert.equal(broken.stats.status, 'error');
    assert.equal(
      sanitizeNetworkResponse(snapshot(), broken).stats.status,
      'ok',
    );
  }
});

test('feed failures read in plain words, never a raw HTTP code (UI review: "HTTP 503" on Network traffic and Fleet)', async () => {
  const { feedProblem } = await import('../lib/network-response.ts');
  assert.equal(feedProblem('HTTP 503'), 'Darkbloom’s network data isn’t answering right now');
  assert.equal(feedProblem('HTTP 502'), 'Darkbloom’s network data isn’t answering right now');
  assert.equal(feedProblem('HTTP 429'), 'Darkbloom is limiting requests right now');
  assert.equal(feedProblem('HTTP 404'), 'Darkbloom’s network data isn’t available right now');
  assert.equal(
    feedProblem('Connection unavailable'),
    'BloomGauge can’t reach Darkbloom’s network data right now',
  );
  // The history backfill lists its windows.
  assert.equal(
    feedProblem('30d: HTTP 503; 7d: HTTP 503; 24h: unavailable'),
    'Darkbloom’s network data isn’t answering right now',
  );
  assert.equal(
    feedProblem('30d: unavailable; 7d: unavailable'),
    'BloomGauge can’t reach Darkbloom’s network data right now',
  );
  // Already plain: kept, without the period the screens add.
  assert.equal(
    feedProblem('The stats feed returned an incomplete response.'),
    'The stats feed returned an incomplete response',
  );
  for (const none of [null, undefined, '', '  ', 503]) assert.equal(feedProblem(none), null);

  // Every feed the Network tab shows goes through it: the Fleet chips and notice, and the
  // Historical traffic line.
  const value = snapshot();
  value.stats = { status: 'stale', data: value.stats.data, updatedAt: 90, error: 'HTTP 503' };
  value.capacity = { status: 'missing', error: 'Connection unavailable' };
  value.backfill = {
    status: 'partial',
    data: { windows: ['24h'] },
    updatedAt: 100,
    error: '30d: HTTP 503; 7d: HTTP 503',
  };
  const result = sanitizeNetworkResponse(value);
  assert.equal(result.stats.error, 'Darkbloom’s network data isn’t answering right now');
  assert.equal(result.stats.status, 'stale');
  assert.deepEqual(result.stats.data, value.stats.data);
  assert.equal(result.capacity.error, 'BloomGauge can’t reach Darkbloom’s network data right now');
  assert.equal(result.backfill.error, 'Darkbloom’s network data isn’t answering right now');
  assert.equal(result.totals.error, undefined);
  for (const key of ['capacity', 'stats', 'totals', 'series', 'backfill'])
    assert.doesNotMatch(String(result[key].error ?? ''), /HTTP|\d{3}/);
  // The screens: the Fleet notice ends its sentence; the chips show the words as they are.
  const fs = await import('node:fs');
  const tab = fs.readFileSync(new URL('../components/dashboard/network-tab.tsx', import.meta.url), 'utf8');
  assert.match(tab, /data\?\.stats\?\.error\s*\?\s*`\$\{data\.stats\.error\}\.`/);
  assert.match(tab, /Historical traffic: \{data\.backfill\.error\}\./);
  assert.match(tab, /\(data\?\.\[k\]\?\.error \?\? 'Connecting'\)/);
});
