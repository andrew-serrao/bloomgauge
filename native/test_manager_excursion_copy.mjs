import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import { excursionProgress } from '../lib/optimizer-manager.ts';
const read = (relative) =>
  fs.readFileSync(new URL(relative, import.meta.url), 'utf8');
test('the excursion card says evidence brings it home, with 24 h only as the latest time', () => {
  const card = read('../components/dashboard/manager-status.tsx');
  // The one rule (Oct 6): back once home pays as much again over the window. Copy cut (Oct 8):
  // the rule is in the card's "Why?" ⓘ; the row keeps the elapsed time and the latest time.
  assert.match(
    card,
    /'It comes back once the model it left pays as much again over the last hour, or sooner if pay drops\.'/,
  );
  assert.doesNotMatch(card, /evidence fades/);
  assert.match(
    card,
    /so far · back by\{' '\}\s+\{at\(\(excursion\.startedAt \?\? now\) \+ progress\.maxSeconds, now\)\}\{' '\}\s+at the latest/,
  );
  assert.doesNotMatch(
    card,
    /\{duration\(progress\.maxSeconds\)\} · returns home by/,
  );
});
test('a demand-spike excursion says what brings it home (early when demand collapses, B34) and predicts no gain', () => {
  const card = read('../components/dashboard/manager-status.tsx');
  assert.match(
    card,
    /'It comes back early if demand collapses and no paid job arrives for 10 min; after 30 min, once the spike is over or no paid job arrives for 15 min\.'/,
  );
  assert.match(card, /\{returnRule \? ` \$\{returnRule\}` : ''\}/);
  // Redesign pass 2: the rate in ≈¢/h (lib/optimizer-manager.ts rate).
  assert.match(card, /`Demand spike · \$\{excursion\.from \? label\(excursion\.from\) : 'the model it left'\} pays \$\{approx\(rate\(progress\.predicted\)\)\}`/);
});
test('an excursion known only from the 3-second summary uses the 24-hour cap', () => {
  const now = 1_790_000_000;
  const p = excursionProgress(
    {
      target: 'qwen3.5-35b-a3b',
      startedAt: now - 1800,
      maxMinutes: null,
      predictedUsdPerHour: 0.3,
      realizedUsdPerHour: null,
    },
    now,
  );
  assert.equal(p.maxSeconds, 24 * 3600);
  assert.equal(p.left, 24 * 3600 - 1800);
});
test('under the manager the limits count excursions and the setting names the daily cap', () => {
  const panel = read('../components/dashboard/demand-auto.tsx');
  assert.match(
    panel,
    /`Excursions only; never more than \$\{EXCURSIONS_PER_DAY\} a day\.`/,
  );
  assert.match(
    panel,
    /\{excursions\.used\} \/ \{excursions\.limit\} excursions in 24h/,
  );
  assert.match(
    panel,
    /const excursions = excursionsInDay\(data\.runs, data\.limits\.switchLimit, now\);/,
  );
});
test('the first-On manager dialog no longer offers the retired network evidence switch', () => {
  // 1.63 retired it (native/optimizer.py forces managerExcursions to 0 at start).
  const intro = read('../components/dashboard/optimizer-intro.tsx');
  assert.doesNotMatch(intro, /Switch on strong network\s+evidence|EXCURSIONS_PER_DAY/);
  assert.doesNotMatch(intro, /on by default/);
});
test('only the Manager remains: no demand-following copy, and On never waits for a strategy', () => {
  const panel = read('../components/dashboard/demand-auto.tsx');
  // Copy cut (Oct 8): "What limits a switch?" is one ⓘ on the limits row.
  assert.match(panel, /a failed\s+switch restores the previous model/);
  assert.match(
    panel,
    /A model that fails to load\s+as an automatic move is skipped for 24 h, then 48 and 96 h/,
  );
  assert.doesNotMatch(panel, /A failed load pauses automation|unpaid trial|Learning boost|protect level/);
  const live = read('../components/dashboard/optimizer-live.tsx');
  assert.match(live, /<h2>Model comparisons<\/h2>/);
  assert.doesNotMatch(live, /Next candidates|Measuring a trial/);
  const card = read('../components/dashboard/optimizer-control.tsx');
  assert.doesNotMatch(card, /knownStrategy|optimizerStrategy|Learning boost/);
  assert.doesNotMatch(card, /function chooseOn\(/);
});
test('the Guide no longer carries the retired network evidence rule', () => {
  // #45 retired the evidence switch (5 Macs like yours, 1.5 times as much, 3 moves a day); the
  // Guide describes Off and Custom rules instead (Standard went with the home model in 1.66).
  const guide = read('../lib/guide-content.ts');
  assert.doesNotMatch(guide, /Macs\s+like\s+yours\s+\(or with the same chip\)/);
  assert.doesNotMatch(guide, /At most 3 moves a day/);
  assert.match(guide, /Off \(the default\) or Custom rules/);
});
