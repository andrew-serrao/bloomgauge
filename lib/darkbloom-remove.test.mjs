import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import {
  chosenBytes,
  folderLabel,
  lastRemoval,
  readRemoval,
  removalSteps,
  removeRequest,
  size,
  trashLabel,
} from './darkbloom-remove.ts';

// GET /api/darkbloom-setup/remove (darkbloom_setup.removal_view).
const raw = (extra = {}) => ({
  installed: 'verified',
  running: true,
  linked: true,
  trash: [
    '~/Library/LaunchAgents/io.darkbloom.provider.plist',
    '~/Library/LaunchAgents/io.darkbloom.watchdog.plist',
    '~/.darkbloom',
  ],
  models: [
    {
      name: 'models--gemma-4-26b-qat-4bit',
      bytes: 15_640_000_000,
      model: 'gemma-4-26b-qat-4bit',
      displayName: 'Gemma 4 26B',
    },
    { name: 'models--mlx-community--Qwen3.5-9B-4bit', bytes: 6_100_000_000 },
  ],
  last: null,
  ...extra,
});

test('the view is read only when its shape is right', () => {
  const view = readRemoval(raw());
  assert.equal(view.trash.length, 3);
  // Darkbloom's display name leads, with the id in small type; else the folder as an id.
  assert.deepEqual(
    view.models.map((m) => [m.label, m.id]),
    [
      ['Gemma 4 26B', 'gemma-4-26b-qat-4bit'],
      ['mlx-community/Qwen3.5-9B-4bit', null],
    ],
  );
  const plain = readRemoval(
    raw({
      models: [
        { name: 'models--x', bytes: 1, displayName: '<b>x</b>', model: 'x' },
      ],
    }),
  );
  assert.deepEqual([plain.models[0].label, plain.models[0].id], ['x', null]);
  for (const bad of [
    null,
    [],
    { ...raw(), installed: 'x' },
    { ...raw(), trash: 'x' },
  ])
    assert.equal(readRemoval(bad), null);
  // Only listed kinds of paths and model folders are shown (and so can be sent back).
  const odd = readRemoval(
    raw({
      trash: ['/etc/passwd', '~/.darkbloom'],
      models: [
        { name: '../..', bytes: 1 },
        { name: 'models--ok', bytes: -1 },
        { name: 'models--ok', bytes: 5 },
      ],
    }),
  );
  assert.deepEqual(odd.trash, ['~/.darkbloom']);
  assert.deepEqual(
    odd.models.map((m) => m.name),
    ['models--ok'],
  );
});

test('the confirmation says what happens, in plain words', () => {
  const view = readRemoval(raw());
  const steps = removalSteps(view);
  assert.match(steps[0], /Stops Darkbloom .* signs this Mac out/);
  assert.match(steps[1], /Moves these to the Trash\. Nothing is deleted/);
  assert.equal(
    trashLabel('~/.darkbloom'),
    'Darkbloom itself, its login and its settings',
  );
  assert.match(trashLabel(view.trash[0]), /background service/);
  assert.match(trashLabel(view.trash[1]), /watchdog/);
  // A Darkbloom that doesn't verify is never run, only moved.
  assert.match(
    removalSteps(readRemoval(raw({ installed: 'unverified' })))[0],
    /doesn’t run it/,
  );
});

test('models are separate tick boxes, with sizes; only ticked ones are sent', () => {
  const view = readRemoval(raw());
  assert.equal(size(view.models[0].bytes), '15.6 GB');
  assert.equal(size(812_000_000), '812 MB');
  assert.equal(chosenBytes(view, new Set()), 0);
  assert.equal(
    chosenBytes(view, new Set(['models--gemma-4-26b-qat-4bit'])),
    15_640_000_000,
  );
  assert.deepEqual(removeRequest('id', ['b', 'a', 'a']), {
    action: 'remove',
    requestId: 'id',
    confirm: true,
    models: ['a', 'b'],
  });
  assert.equal(folderLabel('models--org--name'), 'org/name');
  const tsx = readFileSync(
    new URL('../components/dashboard/darkbloom-remove.tsx', import.meta.url),
    'utf8',
  );
  // Unticked by default each time the confirmation opens.
  assert.match(tsx, /setConfirming\(true\);\s*setChosen\(new Set\(\)\);/);
  assert.match(tsx, /Remove Darkbloom from this Mac…/);
});

test('the result after a removal', () => {
  assert.equal(lastRemoval(readRemoval(raw())), null);
  assert.match(
    lastRemoval(
      readRemoval(raw({ last: { status: 'done', notes: [], at: 1 } })),
    ),
    /moved to the Trash/,
  );
  assert.match(
    lastRemoval(
      readRemoval(
        raw({
          last: {
            status: 'failed',
            notes: ['Not moved to the Trash: ~/.darkbloom'],
            at: 1,
          },
        }),
      ),
    ),
    /didn’t finish\. Not moved to the Trash: ~\/\.darkbloom/,
  );
});

test('More › This Mac holds the Darkbloom card (#darkbloom); the old id still opens it', () => {
  const nav = readFileSync(
    new URL('../components/dashboard/app-navigation.tsx', import.meta.url),
    'utf8',
  );
  assert.match(nav, /\['this-mac', 'This Mac'\]/);
  const page = readFileSync(
    new URL('../app/page.tsx', import.meta.url),
    'utf8',
  );
  // Redesign pass 2 (spec §4 More): Hardware, Energy, then the Darkbloom install, so Remove is
  // at the bottom.
  assert.match(
    page,
    /<AppScreen name="this-mac">\s*<section id="hardware" className="screen-section">\s*<HardwareCard[\s\S]*?<section id="energy" className="screen-section">\s*<WorthRunningCard[\s\S]*?<EnergyPanel[\s\S]*?<section id="darkbloom" className="screen-section">\s*<DarkbloomScreen[\s\S]*?<\/section>\s*<\/AppScreen>/,
  );
  const legacy = readFileSync(
    new URL('../lib/legacy-screens.ts', import.meta.url),
    'utf8',
  );
  assert.match(legacy, /darkbloom: 'this-mac#darkbloom'/);
});
