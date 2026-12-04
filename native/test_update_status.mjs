import assert from 'node:assert/strict';
import fs from 'node:fs';
import test from 'node:test';
import ts from 'typescript';
const source = ts.transpileModule(
  fs.readFileSync(new URL('../lib/update-status.ts', import.meta.url), 'utf8'),
  {
    compilerOptions: {
      module: ts.ModuleKind.ESNext,
      target: ts.ScriptTarget.ES2022,
    },
  },
).outputText;
const { validUpdateStatus, locationNotice, restartNote } = await import(
  'data:text/javascript;base64,' + Buffer.from(source).toString('base64')
);
const state = () => ({
  requestId: null,
  available: true,
  installedVersion: '1.36.7',
  automaticChecks: false,
  automaticUpdates: false,
  canCheck: true,
  checking: false,
  lastCheck: null,
  status: 'idle',
  error: null,
});
test('native settings and asynchronous update outcomes validate without implying opt-in', () => {
  for (const status of [
    'idle',
    'checking',
    'update-available',
    'up-to-date',
    'error',
    'blocked',
    'ready-to-install',
    'installing',
  ]) {
    assert.equal(validUpdateStatus({ ...state(), status }), true);
  }
  assert.equal(validUpdateStatus({ ...state(), available: false }), true);
  // Restart to update (beta 51): optional, so an older app's status still validates.
  for (const restartSuggested of [true, false])
    assert.equal(validUpdateStatus({ ...state(), restartSuggested }), true);
});
test('Restart to update is offered only by an explicit boolean', () => {
  for (const restartSuggested of ['true', 1, null, {}])
    assert.equal(
      validUpdateStatus({ ...state(), restartSuggested }),
      false,
      JSON.stringify(restartSuggested),
    );
});
test('malformed native messages cannot render invalid dates or controls', () => {
  for (const patch of [
    { lastCheck: NaN },
    { lastCheck: Infinity },
    { lastCheck: -1 },
    { lastCheck: 1e15 },
    { available: 'true' },
    { automaticChecks: 'yes' },
    { automaticUpdates: 1 },
    { automaticUpdates: undefined },
    { canCheck: 1 },
    { checking: null },
    { installedVersion: null },
    { installedVersion: 'a'.repeat(100) },
    { requestId: {} },
    { status: 'anything' },
    { error: { message: 'broken' } },
  ]) {
    assert.equal(
      validUpdateStatus({ ...state(), ...patch }),
      false,
      JSON.stringify(patch),
    );
  }
  assert.equal(validUpdateStatus(null), false);
});
test('where the app runs from is optional and one of four places', () => {
  for (const location of ['applications', 'disk-image', 'temporary', 'elsewhere'])
    assert.equal(validUpdateStatus({ ...state(), location }), true, location);
  for (const location of ['/Volumes/BloomGauge', 'Applications', 1, null])
    assert.equal(
      validUpdateStatus({ ...state(), location }),
      false,
      JSON.stringify(location),
    );
});
test('outside Applications the page says why and how to move it, in plain steps', () => {
  assert.equal(locationNotice('applications'), null);
  assert.equal(locationNotice(undefined), null);
  for (const location of ['disk-image', 'temporary', 'elsewhere']) {
    const notice = locationNotice(location);
    assert.equal(notice.title, 'Move BloomGauge to your Applications folder');
    assert.equal(notice.steps.length, 3);
    assert.match(notice.steps[0], /^In Finder, drag BloomGauge into the Applications folder/);
    assert.equal(notice.steps[1], 'Quit BloomGauge. Darkbloom keeps running.');
    assert.doesNotMatch(JSON.stringify(notice), /Terminal|sudo|darkbloom /);
  }
  assert.match(locationNotice('disk-image').reason, /disk image, so it can’t install updates/);
  assert.match(locationNotice('elsewhere').reason, /so updates may not install/);
  assert.equal(
    restartNote,
    'BloomGauge restarts in a few seconds. Darkbloom keeps running.',
  );
});
