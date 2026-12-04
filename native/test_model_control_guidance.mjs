import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
const read = (relative) =>
  fs.readFileSync(new URL(relative, import.meta.url), 'utf8');
test('current navigation names model controls without restoring a Controller tab', () => {
  const navigation = read('../components/dashboard/app-navigation.tsx');
  // Beta 56: the model controls are the #controls card on Control → Now.
  assert.doesNotMatch(navigation, /'Model controls'/);
  assert.doesNotMatch(navigation, /\bController\b/);
  // Control's tabs (1.63): Now / Manager's rule. Analysis is its own tab.
  assert.match(
    navigation,
    /\['now', 'Now'\],\s*\['rule', 'Manager Switching Rules'\],/,
  );
  const control = read('../components/dashboard/optimizer-control.tsx');
  assert.match(control, /<div\s+id="controls"\s+className="optimizer-manual-inline"[\s\S]*?<ManualModelControl/);
});
test('current UI guidance uses the simplified model controls', () => {
  for (const file of [
    'first-launch',
    'demand-auto',
    'earnings-pulse',
    'optimizer-live',
    'manual-model',
  ])
    assert.doesNotMatch(
      read(`../components/dashboard/${file}.tsx`),
      /\bController\b/,
      file,
    );
  const manual = read('../components/dashboard/manual-model.tsx');
  // Short since the Oct 8 copy cut; the stop confirmation still says what Stop pauses.
  // 1.62: no Prepare, Start or Switch buttons exist; any pick sets it up (manual_selection
  // setupEndpoint). Oct 24 audit (L-1): the card prints serviceNotes(); the sentence is
  // PREWARM_SETUP_TEXT in lib/manual-control.ts, so it is said once.
  assert.match(manual, /serviceNotes\(data, stopped\)\.map/);
  assert.doesNotMatch(manual, /Pre-warming is set up the next time/);
  assert.match(
    read('../lib/manual-control.ts'),
    /Pre-warming is set up the next time you choose a model and Confirm\./,
  );
  assert.doesNotMatch(manual, /Prepare, Start or Switch/);
  // 1.60: the phone prepares too, so it gets the same line (no 'on the Mac').
  assert.doesNotMatch(manual, /Set up pre-warming on the Mac\./);
  assert.match(
    manual,
    /Stops Darkbloom and pauses automatic switching\. Active requests\s+may\s+be interrupted\./,
  );
});
test('current setup and tester guides do not point to removed controls', () => {
  for (const file of ['BETA_README.txt', 'beta/TESTER_GUIDE.md']) {
    const value = read(file);
    assert.doesNotMatch(
      value,
      /Optimizer (?:>|→) Controller|Open Controller|use Enable pre-warming|Resume saved plan/,
    );
    assert.match(
      value,
      /use Prepare for the current running model, or Start or Switch/,
    );
    assert.match(value, /Endpoint configuration stays Mac-only/);
  }
});
test('the Optimizer tab names no Terminal command (Andrew, Oct 1: in-app actions only)', () => {
  const tab = read('../components/dashboard/optimizer-tab.tsx');
  // The out-of-catalog notice says what it means, with no `darkbloom models remove`.
  assert.match(
    tab,
    /so the network won’t send\{' '\}\s*\{offeredNotInCatalog\.length === 1 \? 'it' : 'them'\} work while/,
  );
  // Cache cleanup is the in-app approval in Model controls, not a copied purge command.
  assert.match(tab, /Enable cache cleanup in\s+Model &amp; service details on Control → Now/);
  assert.doesNotMatch(
    tab,
    /darkbloom models remove|sudo \/usr\/sbin\/purge|Copy purge command|in Terminal/,
  );
});
test('the multi-model notice is true for the manager and flags removed models still offered', () => {
  const tab = read('../components/dashboard/optimizer-tab.tsx');
  assert.doesNotMatch(tab, /Earnings, traffic and the dashboards work either/);
  assert.doesNotMatch(tab, /The optimizer switches one model at a time/);
  assert.match(tab, /The Manager runs one model, or a pair without Gemma/);
  assert.match(tab, /Restart\s+Darkbloom\s+to stop offering removed models/);
  assert.match(tab, /offeredNotDownloaded/);
});
