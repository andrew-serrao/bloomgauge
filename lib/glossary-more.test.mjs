// The glossary (Andrew approved Oct 6) on My Macs' neighbours: the More screens. Cheap text
// checks that the old names stay gone: tokens per second, pace, USD per hour, uptime, quote.
import test from 'node:test';
import assert from 'node:assert/strict';
import { existsSync, readFileSync } from 'node:fs';

const read = (path) =>
  readFileSync(new URL(`../${path}`, import.meta.url), 'utf8').replace(
    /^\s*\/\/.*$|\/\*[\s\S]*?\*\//gm,
    '',
  );

test('Throughput reads tokens per hour (×3600), never tokens/s or pace', () => {
  const pulse = read('components/dashboard/traffic-pulse.tsx');
  assert.match(pulse, /const PER_HOUR = 3600;/);
  assert.match(pulse, /'tokens \/ hour'/);
  assert.match(pulse, /label: 'Tokens \/ hour'/);
  assert.match(pulse, /scale=\{tokens \? PER_HOUR : 1\}/);
  assert.doesNotMatch(pulse, /tokens \/ sec|Tokens \/ sec|pace'|pace`|Ready · idle/);
  const trend = read('components/dashboard/rate-trend.tsx');
  assert.doesNotMatch(trend, /recorded pace|\} pace`|rolling rate/);
  assert.match(trend, /rate60: p\.rate60 == null \? null : p\.rate60 \* scale/);
  // The Throughput panel only (Overview's optional tiles are another lane's). Beta 56 took its
  // live chart out: Traffic's above is the one tokens chart on More › Activity (TRIM-UI).
  const all = read('app/page.tsx');
  const page = all.slice(
    all.indexOf('function ThroughputPanel'),
    all.indexOf('export default function Dashboard'),
  );
  assert.ok(page.length > 500);
  assert.doesNotMatch(page, /tok\/s|Live tokens \/ second|throughputSeries/);
  const forecast = read('components/dashboard/forecast.tsx');
  assert.doesNotMatch(forecast, /End-of-hour estimate|Expected pace|tok\/s|recent pace/);
  assert.match(forecast, /tokensPerHourLabel\(t\.expectedRate \* 3600\)/);
});

test('pay per hour on More screens reads ¢/h; Ready is never uptime; Price is never a quote', () => {
  const energy = read('components/dashboard/operating-history.tsx');
  assert.doesNotMatch(energy, /USD \/ observed hour|\bQuiet\b/);
  assert.match(energy, /unit="¢\/h · observed hours"/);
  const traffic = read('components/dashboard/network-contributions.tsx');
  assert.doesNotMatch(traffic, /USD \/ elapsed hour/);
  const reputation = read('components/dashboard/reputation.tsx');
  assert.doesNotMatch(reputation, /<span>[^<]*[Uu]ptime[^<]*<\/span>/);
  const workload = read('components/dashboard/workload.tsx');
  assert.doesNotMatch(workload, /quote|payment rate/);
  const hub = read('components/dashboard/app-navigation.tsx');
  assert.doesNotMatch(hub, /Live load/);
  // Community went in beta 56 (its Slack link is in Help).
  assert.ok(
    !existsSync(new URL('../components/dashboard/community-insights.tsx', import.meta.url)),
  );
  const sessions = read('components/dashboard/provider-session.tsx');
  assert.doesNotMatch(sessions, /ready idle time|Ready observations/);
});
