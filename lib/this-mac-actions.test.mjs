import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import {
  appRestartLine,
  readAppRestart,
  restartDarkbloomAnswer,
  restartDarkbloomConfirmation,
  restartAppTitle,
  BACK_SOON,
} from './this-mac-actions.ts';

test('the restart view is read strictly and says where a restart stands', () => {
  const v = { state: 'waiting', detail: 'Restarts after the model change finishes.', updateWaiting: false, requestId: 'x' };
  assert.deepEqual(readAppRestart(v), v);
  assert.equal(readAppRestart({ ...v, state: 'gone' }), null);
  assert.equal(readAppRestart(null), null);
  assert.equal(appRestartLine(v), v.detail);
  assert.equal(appRestartLine({ ...v, state: 'restarting' }), BACK_SOON);
  assert.equal(appRestartLine({ ...v, state: 'idle' }), null);
  assert.equal(restartAppTitle(true), 'Restart BloomGauge and install the update?');
});

test('Restart Darkbloom says what Why not earning? says (the public build has no guardian-why)', () => {
  // Word for word as lib/guardian-why.ts says it (that file can't load here or in the public build).
  const why = readFileSync(new URL('./guardian-why.ts', import.meta.url), 'utf8');
  assert.ok(why.includes(restartDarkbloomConfirmation('${name}').replace('${name}', '${name}')));
  assert.ok(why.includes("'Restarting · base reward skips ~1 payment'"));
  assert.ok(why.includes("'The restart wasn’t accepted. Try again in a minute.'"));
  assert.deepEqual(restartDarkbloomAnswer({ restart: { ok: true } }), {
    ok: true,
    text: 'Restarting · base reward skips ~1 payment',
  });
  assert.equal(restartDarkbloomAnswer({ restart: { ok: false, reason: 'Limit.' } }).text, 'Limit.');
  assert.equal(restartDarkbloomAnswer({ error: 'No.' }).text, 'No.');
  assert.equal(
    restartDarkbloomAnswer(null).text,
    'The restart wasn’t accepted. Try again in a minute.',
  );
  const row = readFileSync(new URL('../components/dashboard/this-mac-actions.tsx', import.meta.url), 'utf8');
  assert.doesNotMatch(row, /lib\/guardian-/);
});

test('only a handed-over restart reloads the page when the Mac answers again', () => {
  const row = readFileSync(new URL('../components/dashboard/this-mac-actions.tsx', import.meta.url), 'utf8');
  assert.match(row, /restartingRef\.current = restart\?\.state === 'restarting';/);
  assert.match(row, /restart\?\.state === 'waiting'/); // the button waits too
});

test('1.62 polish 13: no Prepare tile; the model card says when pre-warming needs setting up', () => {
  // The tile only scrolled to the model controls; there is no Prepare action.
  const row = readFileSync(new URL('../components/dashboard/this-mac-actions.tsx', import.meta.url), 'utf8');
  assert.doesNotMatch(row, /Prepare|endpointSetupRequired|this-mac-flag|navigate\(/);
  const card = readFileSync(new URL('../components/dashboard/manual-model.tsx', import.meta.url), 'utf8');
  // Oct 24 audit (L-1): the card prints serviceNotes(); the setup sentence is
  // PREWARM_SETUP_TEXT in lib/manual-control.ts, so the card does not carry its own copy.
  assert.match(card, /serviceNotes\(data, stopped\)\.map\(\(note\) => \(\s*<p key=\{note\}>\{note\}<\/p>/);
  assert.doesNotMatch(card, /Pre-warming is set up the next time/);
  const rules = readFileSync(new URL('./manual-control.ts', import.meta.url), 'utf8');
  assert.match(
    rules,
    /PREWARM_SETUP_TEXT =\s*'Pre-warming is set up the next time you choose a model and Confirm\.';/,
  );
  assert.match(rules, /if \(provider\.endpointSetupRequired\) \{\s*add\(/);
});
