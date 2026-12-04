// One name per number (glossary, Andrew Oct 6), the UI review's "Fix first" slips: two
// numbers under one label, or one number shown twice.
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';

const read = (p) => fs.readFileSync(new URL(p, import.meta.url), 'utf8');

test('$ per 1M tokens: all tokens and output tokens never share a label, and neither is "Price"', () => {
  // Workload showed Gemma at $0.044 (all tokens), History $2.050 (output tokens), both
  // "/ 1M tokens".
  const workload = read('../components/dashboard/workload.tsx');
  const history = read('../components/dashboard/model-history.tsx');
  assert.match(workload, /label: 'Earned per 1M tokens \(in \+ out\)'/);
  assert.match(workload, /unit: '\$ per 1M tokens \(in \+ out\)'/);
  assert.match(workload, /label: 'Earned per 1M output tokens'/);
  assert.match(workload, /unit: '\$ per 1M output tokens'/);
  assert.match(workload, /<span>Earned per 1M tokens \(in \+ out\)<\/span>/);
  assert.match(workload, /Earned per 1M tokens \(in \+ out\)\{' '\}\s*<strong>\{money\(r\.usdPerMillionTokens\)\}/);
  assert.doesNotMatch(workload, /USD \/ 1M|Earnings \/ 1M tokens|per million total/);
  // History's readout names its basis, the one its heading reads.
  assert.match(
    history,
    /\{yieldMoney\(rate, 3\)\} per 1M\{' '\}\s*\{totalTokens \? 'tokens \(in \+ out\)' : 'output tokens'\}/,
  );
  assert.doesNotMatch(history, /\{yieldMoney\(rate, 3\)\} \/ 1M tokens/);
  // "Price" stays Darkbloom's list price, input / output.
  assert.match(workload, /Price, input \/ output/);
});

test('Energy shows one electricity cost, and says which minutes it covers', () => {
  // The review: "Estimated AC cost $0.0028" above and "Estimated electricity $0.0025" below.
  const energy = read('../components/dashboard/operating-history.tsx');
  assert.doesNotMatch(energy, /Estimated AC cost|totals\.costUsd/);
  assert.equal(energy.match(/money\(c\.costUsd\)/g).length, 1);
  assert.match(energy, /Electricity cost, est\./);
  assert.match(energy, /`over the \$\{num\(c\.seconds \/ 60\)\} minutes compared`/);
  assert.match(energy, /After electricity<strong>\{money\(c\?\.afterCostUsd\)\}/);
  assert.match(energy, /label: 'Electricity cost, est\.'/);
});

test('network-wide token rates read "Network tokens/s", never this Mac’s Tokens/hour', () => {
  // BK Onboarding's ask (glossary, Oct 6): Fleet, Across the week and Network contributions.
  const fleet = read('../components/dashboard/network-tab.tsx');
  const weekly = read('../components/dashboard/network-weekly.tsx');
  const contributions = read('../components/dashboard/network-contributions.tsx');
  assert.match(fleet, /\[\s*'Network tokens\/s \(capacity\)',\s*num\(stats\?\.network_capacity_tps\),?\s*\]/);
  assert.doesNotMatch(fleet, /Reported capacity|network_capacity_tps\)\} tok\/s/);
  assert.match(weekly, /\{ value: 'tokensPerSecond', label: 'Network tokens\/s' \}/);
  assert.match(weekly, /: 'network tokens\/s';/);
  assert.doesNotMatch(weekly, /Output tokens \/ second|output tokens \/ sec/);
  assert.match(contributions, /\{ value: 'tokens', label: 'Network tokens\/s' \}/);
  assert.match(contributions, /tokens: 'network tokens\/s',/);
  assert.doesNotMatch(contributions, /output tokens \/ sec/);
});
