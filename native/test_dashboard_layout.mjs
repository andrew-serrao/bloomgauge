import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import {
  DASHBOARD_ROW_SNAP,
  OVERVIEW_REVISION,
  canMoveWidget,
  dashboardGrid,
  dashboardWidgets,
  dashboardLayoutKey,
  defaultDashboardLayout,
  dropWidget,
  fitWidgetColumn,
  flowColumns,
  moveWidget,
  packDashboard,
  placeDashboard,
  readDashboardLayout,
  serializeDashboardLayout,
  widgetSpan,
} from '../lib/dashboard-layout.ts';

const desktop = dashboardGrid(false);
const narrow = dashboardGrid(false, true);
const phone = dashboardGrid(true);
const GAP = desktop.gap;

/** A desktop layout showing only `cards` ([id, width, column]) in this order. */
function layoutOf(cards, base = defaultDashboardLayout(false)) {
  const ids = cards.map(([id]) => id);
  const layout = {
    ...base,
    order: [...ids, ...base.order.filter((id) => !ids.includes(id))],
    hidden: base.order.filter((id) => !ids.includes(id)),
    widths: { ...base.widths },
    columns: { ...base.columns },
  };
  for (const [id, width, x] of cards) {
    layout.widths[id] = width;
    if (x != null) layout.columns[id] = x;
  }
  return layout;
}
const at = (placements, id) => placements.find((p) => p.id === id);
const visibleOrder = (layout) =>
  layout.order.filter((id) => !layout.hidden.includes(id));
/** No card overlaps another, and every card rests on something (or the top): no holes. */
function assertPacked(placements, grid = desktop, snap = 0) {
  for (const a of placements)
    for (const b of placements) {
      if (a === b || a.h === 0 || b.h === 0) continue;
      const cols = a.x < b.x + b.span && b.x < a.x + a.span;
      const rows = a.y < b.y + b.h && b.y < a.y + a.h;
      assert.ok(!(cols && rows), `${a.id} overlaps ${b.id}`);
    }
  for (const p of placements) {
    if (p.y === 0 || p.h === 0) continue;
    const rest = Math.max(
      0,
      ...placements
        .filter(
          (q) =>
            q !== p &&
            q.h > 0 &&
            q.y + q.h <= p.y &&
            q.x < p.x + p.span &&
            p.x < q.x + q.span,
        )
        .map((q) => q.y + q.h + grid.gap),
    );
    assert.ok(
      p.y - rest <= snap,
      `${p.id} floats ${p.y - rest}px above the card below it`,
    );
  }
}

test('desktop and phone retain independent defaults and storage keys', () => {
  assert.notEqual(dashboardLayoutKey(true), dashboardLayoutKey(false));
  // TRIM-UI (beta 55): the first page is the hero, the money tiles, Model demand and the
  // days; everything else is opt-in from Edit layout, on desktops and phones alike.
  // The balance and lifetime tiles too, since the hero's balance line carries both (Andrew,
  // Oct 6 round 2); they stay in Edit layout.
  const optIn = [
    'balance',
    'lifetime',
    'throughput',
    'requests',
    'optimizer',
    'earnings',
    'power',
    'gpu',
    'powerHistory',
  ];
  assert.deepEqual(defaultDashboardLayout(false).hidden, optIn);
  assert.deepEqual(defaultDashboardLayout(true).hidden, optIn);
  assert.deepEqual(defaultDashboardLayout(false).order.slice(0, 5), [
    'pulse',
    'balance',
    'lifetime',
    'demand',
    'daily',
  ]);
  assert.equal(defaultDashboardLayout(false).widths.pulse, 'full');
  // The v2 key: layouts saved under v1 keep the old page, so they are left behind.
  assert.match(dashboardLayoutKey(false), /\.v2\.desktop$/);
  const a = defaultDashboardLayout(false);
  a.order.reverse();
  a.widths.balance = 'full';
  a.columns.pulse = 3;
  assert.equal(defaultDashboardLayout(false).order[0], 'pulse');
  // The two money tiles share a row under the hero when someone adds them back.
  assert.equal(defaultDashboardLayout(false).widths.balance, 'half');
  assert.equal(defaultDashboardLayout(false).widths.lifetime, 'half');
  assert.equal(defaultDashboardLayout(false).columns.pulse, 0);
});

test('default columns are where CSS grid used to put each card', () => {
  const d = defaultDashboardLayout(false).columns;
  assert.deepEqual([d.balance, d.lifetime], [0, 2]);
  assert.equal(d.pulse, 0);
  assert.equal(d.demand, 0);
  assert.equal(d.daily, 0);
  assert.equal(d.powerHistory, 0);
  // Hidden opt-in tiles would start a new row of tiles if shown.
  assert.deepEqual([d.throughput, d.requests], [0, 1]);
  assert.equal(d.optimizer, 2);
  assert.deepEqual([d.power, d.gpu], [0, 1]);
  const p = defaultDashboardLayout(true).columns;
  assert.deepEqual([p.balance, p.lifetime], [0, 1]);
  assert.deepEqual([p.power, p.gpu], [0, 1]);
});

test('flowColumns follows CSS row-by-row placement: a card that does not fit starts a row', () => {
  const cols = flowColumns(
    [
      { id: 'balance', span: 1 },
      { id: 'lifetime', span: 1 },
      { id: 'throughput', span: 1 },
      { id: 'pulse', span: 2 }, // only one column left: new row
      { id: 'optimizer', span: 2 },
      { id: 'demand', span: 4 },
      { id: 'daily', span: 2 },
      { id: 'earnings', span: 4 }, // right half left empty
      { id: 'requests', span: 1 },
    ],
    4,
  );
  assert.deepEqual(cols, {
    balance: 0,
    lifetime: 1,
    throughput: 2,
    pulse: 0,
    optimizer: 2,
    demand: 0,
    daily: 0,
    earnings: 0,
    requests: 0,
  });
});

test('spans match the CSS: quarter/half/full on desktops, tiles 2-up on narrow windows and phones', () => {
  assert.equal(widgetSpan('balance', 'compact', desktop), 1);
  assert.equal(widgetSpan('pulse', 'half', desktop), 2);
  assert.equal(widgetSpan('daily', 'full', desktop), 4);
  assert.equal(widgetSpan('balance', 'compact', narrow), 2);
  assert.equal(widgetSpan('balance', 'half', narrow), 2);
  assert.equal(widgetSpan('balance', 'full', narrow), 4);
  assert.equal(widgetSpan('pulse', 'half', narrow), 4);
  assert.equal(widgetSpan('balance', 'compact', phone), 1);
  assert.equal(widgetSpan('balance', 'half', phone), 2);
  assert.equal(widgetSpan('pulse', 'half', phone), 2);
});

test('the reported bug: a half card below a short half rises into the space a tall neighbour leaves', () => {
  // Old CSS grid: a row is as tall as its tallest card, so `daily` started at 514 px and the
  // space under the short `pulse` (200..514) could never be filled.
  const layout = layoutOf([
    ['pulse', 'half', 0],
    ['optimizer', 'half', 2],
    ['daily', 'half', 0],
  ]);
  const heights = { pulse: 200, optimizer: 500, daily: 100 };
  const { placements, height } = placeDashboard(layout, desktop, heights);
  assert.equal(at(placements, 'daily').y, 200 + GAP);
  assert.equal(at(placements, 'daily').x, 0);
  assert.equal(height, 500);
  assertPacked(placements);
});

test('a card spanning several columns rests on the lowest card above any of them', () => {
  const { placements, height } = packDashboard(
    [
      { id: 'balance', x: 0, span: 1 },
      { id: 'lifetime', x: 3, span: 1 },
      { id: 'pulse', x: 1, span: 2 }, // the middle columns are free: it sits in the top row
      { id: 'earnings', x: 0, span: 4 },
    ],
    { balance: 100, lifetime: 300, pulse: 150, earnings: 50 },
    desktop,
  );
  assert.equal(at(placements, 'pulse').y, 0);
  assert.equal(at(placements, 'earnings').y, 300 + GAP);
  assert.equal(height, 300 + GAP + 50);
  assertPacked(placements);
});

test('side-by-side cards stay level when the cards above them differ by a line of text', () => {
  const layout = layoutOf([
    ['balance', 'compact', 0],
    ['lifetime', 'compact', 1],
    ['throughput', 'compact', 2],
    ['requests', 'compact', 3],
    ['pulse', 'half', 0],
    ['optimizer', 'half', 2],
  ]);
  const heights = {
    balance: 128,
    lifetime: 146, // one more line of detail text
    throughput: 128,
    requests: 128,
    pulse: 400,
    optimizer: 300,
  };
  const { placements } = placeDashboard(layout, desktop, heights);
  assert.equal(at(placements, 'pulse').y, 146 + GAP);
  assert.equal(at(placements, 'optimizer').y, 146 + GAP);
  assertPacked(placements, desktop, DASHBOARD_ROW_SNAP);
});

test('cards with nothing to show take no space', () => {
  const layout = layoutOf([
    ['balance', 'full', 0],
    ['optimizer', 'full', 0],
    ['daily', 'full', 0],
  ]);
  const { placements } = placeDashboard(layout, desktop, {
    balance: 100,
    optimizer: 0,
    daily: 200,
  });
  assert.equal(at(placements, 'daily').y, 100 + GAP);
});

test('moving up: a half card below a full-width card goes above it, into the space beside the short half', () => {
  // [pulse ½ short][optimizer ½ tall] / [earnings full] / [daily ½ bottom-left]
  const layout = layoutOf([
    ['pulse', 'half', 0],
    ['optimizer', 'half', 2],
    ['earnings', 'full', 0],
    ['daily', 'half', 0],
  ]);
  const heights = { pulse: 200, optimizer: 500, earnings: 300, daily: 150 };
  const before = placeDashboard(layout, desktop, heights).placements;
  assert.equal(at(before, 'daily').y, 500 + GAP + 300 + GAP);
  assert.ok(canMoveWidget(layout, 'daily', 'up', before, desktop));
  assert.equal(canMoveWidget(layout, 'daily', 'down', before, desktop), false);

  const up = moveWidget(layout, 'daily', 'up', before, desktop);
  const once = placeDashboard(up, desktop, heights).placements;
  assert.equal(at(once, 'daily').y, 200 + GAP); // right under the short half
  assert.equal(at(once, 'daily').x, 0);
  assert.equal(at(once, 'earnings').y, 500 + GAP); // still below the tall half
  assert.equal(at(once, 'optimizer').y, 0);
  assertPacked(once);
  // The saved order reads like the screen: top to bottom, left to right.
  assert.deepEqual(visibleOrder(up), [
    'pulse',
    'optimizer',
    'daily',
    'earnings',
  ]);

  const twice = moveWidget(up, 'daily', 'up', once, desktop);
  const top = placeDashboard(twice, desktop, heights).placements;
  assert.equal(at(top, 'daily').y, 0);
  assert.equal(at(top, 'pulse').y, 150 + GAP);
  assert.equal(at(top, 'optimizer').y, 0);
  assert.equal(canMoveWidget(twice, 'daily', 'up', top, desktop), false);
  assertPacked(top);
});

test('moving up keeps cards in other columns where they are', () => {
  // A tall card on the left holds `demand` low; `daily` (full) below everything moves up past
  // `demand` only, and `lifetime`, up on the right, stays on top.
  const layout = layoutOf([
    ['pulse', 'half', 0],
    ['demand', 'half', 0],
    ['lifetime', 'half', 2],
    ['daily', 'full', 0],
  ]);
  const heights = { pulse: 500, demand: 50, lifetime: 50, daily: 100 };
  const before = placeDashboard(layout, desktop, heights).placements;
  const after = placeDashboard(
    moveWidget(layout, 'daily', 'up', before, desktop),
    desktop,
    heights,
  ).placements;
  assert.equal(at(after, 'lifetime').y, 0);
  assert.equal(at(after, 'daily').y, 500 + GAP);
  assert.equal(at(after, 'demand').y, 500 + GAP + 100 + GAP);
  assertPacked(after);
});

test('moving down passes the nearest card below in the same columns', () => {
  const layout = layoutOf([
    ['pulse', 'half', 0],
    ['optimizer', 'half', 2],
    ['earnings', 'full', 0],
  ]);
  const heights = { pulse: 200, optimizer: 100, earnings: 300 };
  const before = placeDashboard(layout, desktop, heights).placements;
  const down = moveWidget(layout, 'optimizer', 'down', before, desktop);
  const after = placeDashboard(down, desktop, heights).placements;
  assert.equal(at(after, 'earnings').y, 200 + GAP);
  assert.equal(at(after, 'optimizer').y, 200 + GAP + 300 + GAP);
  assert.equal(at(after, 'optimizer').x, 2);
  assert.equal(at(after, 'pulse').y, 0);
  assert.equal(canMoveWidget(down, 'optimizer', 'down', after, desktop), false);
  assertPacked(after);
});

test('moving left and right: tiles trade places in a row, a half card slides to the free half', () => {
  const tiles = layoutOf([
    ['balance', 'compact', 0],
    ['lifetime', 'compact', 1],
    ['throughput', 'compact', 2],
    ['daily', 'half', 0],
  ]);
  const heights = { balance: 120, lifetime: 120, throughput: 120, daily: 200 };
  const p = placeDashboard(tiles, desktop, heights).placements;
  assert.equal(canMoveWidget(tiles, 'balance', 'left', p, desktop), false);
  const swapped = moveWidget(tiles, 'balance', 'right', p, desktop);
  assert.equal(swapped.columns.balance, 1);
  assert.equal(swapped.columns.lifetime, 0);
  assert.deepEqual(visibleOrder(swapped).slice(0, 2), ['lifetime', 'balance']);
  const q = placeDashboard(swapped, desktop, heights).placements;
  assert.equal(at(q, 'balance').y, 0);
  assert.equal(at(q, 'lifetime').y, 0);
  // throughput has a free column to its right: it slides one column.
  const slid = moveWidget(tiles, 'throughput', 'right', p, desktop);
  assert.equal(slid.columns.throughput, 3);
  assert.equal(
    canMoveWidget(
      slid,
      'throughput',
      'right',
      placeDashboard(slid, desktop, heights).placements,
      desktop,
    ),
    false,
  );
  // The half card under the tiles moves to the right half and rises under throughput.
  const right = moveWidget(tiles, 'daily', 'right', p, desktop);
  assert.equal(right.columns.daily, 2);
  const r = placeDashboard(right, desktop, heights).placements;
  assert.equal(at(r, 'daily').y, 120 + GAP);
  assert.equal(canMoveWidget(right, 'daily', 'right', r, desktop), false);
  assert.ok(canMoveWidget(right, 'daily', 'left', r, desktop));
});

test('two halves in a row trade places with the cards below them following their columns', () => {
  const layout = layoutOf([
    ['pulse', 'half', 0],
    ['optimizer', 'half', 2],
    ['demand', 'half', 0],
    ['daily', 'half', 2],
  ]);
  const heights = { pulse: 300, optimizer: 100, demand: 50, daily: 50 };
  const p = placeDashboard(layout, desktop, heights).placements;
  const moved = moveWidget(layout, 'pulse', 'right', p, desktop);
  assert.equal(moved.columns.pulse, 2);
  assert.equal(moved.columns.optimizer, 0);
  const q = placeDashboard(moved, desktop, heights).placements;
  assert.equal(at(q, 'pulse').y, 0);
  assert.equal(at(q, 'optimizer').y, 0);
  assert.equal(at(q, 'demand').y, 100 + GAP); // now under the short one
  assert.equal(at(q, 'daily').y, 300 + GAP);
  assertPacked(q);
});

test('full-width cards cannot move sideways', () => {
  const layout = layoutOf([['earnings', 'full', 0]]);
  const p = placeDashboard(layout, desktop, { earnings: 100 }).placements;
  for (const direction of ['left', 'right', 'up', 'down']) {
    assert.equal(
      canMoveWidget(layout, 'earnings', direction, p, desktop),
      false,
    );
    assert.equal(moveWidget(layout, 'earnings', direction, p, desktop), layout);
  }
});

test('dragging a card into empty space puts it there, including the space under a short card', () => {
  const layout = layoutOf([
    ['pulse', 'half', 0],
    ['optimizer', 'half', 2],
    ['earnings', 'full', 0],
    ['daily', 'half', 2],
  ]);
  const heights = { pulse: 200, optimizer: 500, earnings: 300, daily: 150 };
  const without = placeDashboard(
    { ...layout, hidden: [...layout.hidden, 'daily'] },
    desktop,
    heights,
  ).placements;
  // Drop in column 0 just under pulse (the gap beside the tall optimizer).
  const dropped = dropWidget(
    layout,
    'daily',
    { col: 0, y: 230 },
    without,
    desktop,
    150,
  );
  assert.equal(dropped.columns.daily, 0);
  const after = placeDashboard(dropped, desktop, heights).placements;
  assert.equal(at(after, 'daily').y, 200 + GAP);
  assert.equal(at(after, 'earnings').y, 500 + GAP);
  assertPacked(after);
  // Over the top half of a card: above it. Off the bottom: last.
  const top = dropWidget(
    layout,
    'daily',
    { col: 2, y: 10 },
    without,
    desktop,
    150,
  );
  const t = placeDashboard(top, desktop, heights).placements;
  assert.equal(at(t, 'daily').y, 0);
  assert.equal(at(t, 'optimizer').y, 150 + GAP);
  const end = dropWidget(
    layout,
    'daily',
    { col: 5, y: 5000 },
    without,
    desktop,
    150,
  );
  assert.equal(end, layout); // already last, in the right half
});

test('a card made half width goes to the half where it sits highest', () => {
  // The default desktop: tall live earnings on the left, a short optimizer on the right.
  const layout = layoutOf([
    ['balance', 'compact', 0],
    ['lifetime', 'compact', 1],
    ['throughput', 'compact', 2],
    ['requests', 'compact', 3],
    ['pulse', 'half', 0],
    ['optimizer', 'half', 2],
    ['demand', 'full', 0],
    ['earnings', 'full', 0],
  ]);
  const heights = {
    balance: 110,
    lifetime: 110,
    throughput: 110,
    requests: 110,
    pulse: 842,
    optimizer: 275,
    demand: 465,
    earnings: 700,
  };
  const half = fitWidgetColumn(
    { ...layout, widths: { ...layout.widths, demand: 'half' } },
    'demand',
    desktop,
    heights,
  );
  assert.equal(half.columns.demand, 2);
  const p = placeDashboard(half, desktop, heights).placements;
  assert.equal(at(p, 'demand').y, 124 + 275 + GAP);
  assert.equal(at(p, 'earnings').y, 124 + 842 + GAP);
  assertPacked(p);
  // A tie keeps the card's column; narrow windows and hidden cards are left alone.
  const tiles = fitWidgetColumn(layout, 'balance', desktop, heights);
  assert.equal(tiles.columns.balance, 0);
  assert.equal(fitWidgetColumn(layout, 'demand', narrow, heights), layout);
});

test('narrow desktop windows place cards by order; arrows swap neighbours', () => {
  const layout = layoutOf([
    ['balance', 'compact'],
    ['lifetime', 'compact'],
    ['throughput', 'compact'],
    ['requests', 'compact'],
    ['pulse', 'full'],
  ]);
  const heights = Object.fromEntries(layout.order.map((id) => [id, 100]));
  const p = placeDashboard(layout, narrow, heights).placements;
  // Tiles two to a row, everything else full width.
  assert.deepEqual(
    ['balance', 'lifetime', 'throughput', 'requests'].map((id) => [
      at(p, id).x,
      at(p, id).y,
    ]),
    [
      [0, 0],
      [2, 0],
      [0, 100 + GAP],
      [2, 100 + GAP],
    ],
  );
  assert.equal(at(p, 'pulse').span, 4);
  const moved = moveWidget(layout, 'lifetime', 'left', p, narrow);
  assert.deepEqual(visibleOrder(moved).slice(0, 2), ['lifetime', 'balance']);
  assert.deepEqual(moved.columns, layout.columns); // the wide layout is untouched
  const up = moveWidget(layout, 'pulse', 'up', p, narrow);
  assert.equal(
    visibleOrder(up).indexOf('pulse') < visibleOrder(up).indexOf('requests'),
    true,
  );
});

test('phone tiles move between the two halves; other phone cards only up and down', () => {
  const layout = layoutOf(
    [
      ['balance', 'compact', 0],
      ['lifetime', 'compact', 1],
      ['pulse', 'full', 0],
    ],
    defaultDashboardLayout(true),
  );
  const heights = Object.fromEntries(layout.order.map((id) => [id, 100]));
  const p = placeDashboard(layout, phone, heights).placements;
  assert.equal(at(p, 'balance').x, 0);
  assert.equal(at(p, 'lifetime').x, 1);
  const swapped = moveWidget(layout, 'balance', 'right', p, phone);
  assert.equal(swapped.columns.balance, 1);
  assert.equal(swapped.columns.lifetime, 0);
  assert.equal(canMoveWidget(layout, 'pulse', 'left', p, phone), false);
  assert.ok(canMoveWidget(layout, 'pulse', 'up', p, phone));
});

test('moves keep hidden cards, their slots and every width', () => {
  const before = defaultDashboardLayout(true);
  const heights = Object.fromEntries(before.order.map((id) => [id, 100]));
  const p = placeDashboard(before, phone, heights).placements;
  const moved = moveWidget(before, 'daily', 'up', p, phone);
  assert.notEqual(moved, before);
  assert.deepEqual(new Set(moved.order), new Set(before.order));
  assert.deepEqual(moved.hidden, before.hidden);
  assert.deepEqual(moved.widths, before.widths);
  for (const id of before.hidden)
    assert.equal(moved.order.indexOf(id), before.order.indexOf(id));
  assert.equal(moveWidget(before, 'throughput', 'up', p, phone), before);
});

test('unknown, duplicate, missing and oversized saved preferences recover without losing valid choices', () => {
  for (const raw of [
    null,
    'no json',
    'null',
    '{"version":2}',
    ' '.repeat(10001),
  ]) {
    assert.deepEqual(
      readDashboardLayout(raw, true),
      defaultDashboardLayout(true),
    );
  }
  const read = readDashboardLayout(
    JSON.stringify({
      version: 1,
      order: ['optimizer', 'bad', 'optimizer', 'balance'],
      hidden: ['daily', 'bad', 'daily'],
      widths: { pulse: 'compact', balance: 'full', daily: 'arbitrary' },
      columns: { optimizer: 2, balance: 9, pulse: -1, daily: 1.5, bad: 1 },
    }),
    false,
  );
  assert.deepEqual(
    read.order.filter((id) => id === 'optimizer' || id === 'balance'),
    ['optimizer', 'balance'],
  );
  // The hero has no default predecessor, so a save without it gets it first.
  assert.equal(read.order[0], 'pulse');
  assert.equal(read.order[1], 'optimizer');
  assert.equal(read.order.length, dashboardWidgets.length);
  assert.equal(new Set(read.order).size, dashboardWidgets.length);
  // Lifetime, missing from the save and opt-in since the hero's balance line, starts hidden;
  // Balance, shown in this old save, hides too: the hero carries it (Andrew, Oct 6 round 3).
  assert.deepEqual(read.hidden, [
    'daily',
    'balance',
    'lifetime',
    'throughput',
    'requests',
    'earnings',
    'power',
    'gpu',
    'powerHistory',
  ]);
  assert.equal(read.widths.pulse, 'full');
  assert.equal(read.widths.balance, 'full');
  assert.equal(read.widths.daily, 'full');
  assert.equal(read.columns.optimizer, 2);
  for (const id of ['balance', 'pulse', 'daily'])
    assert.ok(
      Number.isInteger(read.columns[id]) &&
        read.columns[id] >= 0 &&
        read.columns[id] < 4,
    );
});

test('saves from before columns keep their look: each card keeps the column it was in', () => {
  // A desktop save from beta 49 or earlier: no columns, optimizer moved first, two halves.
  const old = {
    version: 1,
    order: [
      'optimizer',
      'balance',
      'lifetime',
      'throughput',
      'requests',
      'pulse',
      'demand',
      'earnings',
      'daily',
    ],
    hidden: ['throughput'],
    widths: {
      optimizer: 'half',
      balance: 'compact',
      lifetime: 'compact',
      pulse: 'half',
      demand: 'half',
      daily: 'half',
    },
  };
  const read = readDashboardLayout(JSON.stringify(old), false);
  // The money tiles leave every Overview (the hero carries the balance; Andrew, Oct 6
  // round 3), so the old grid reads without them:
  // [optimizer ½][requests] / [pulse ½][demand ½] / [earnings] / [daily ½]
  assert.ok(read.hidden.includes('balance') && read.hidden.includes('lifetime'));
  assert.deepEqual(
    ['optimizer', 'requests', 'pulse', 'demand', 'earnings', 'daily'].map(
      (id) => read.columns[id],
    ),
    [0, 2, 0, 2, 0, 0],
  );
  assert.deepEqual(
    read.order.filter((id) => old.order.includes(id)),
    old.order,
  );
  assert.equal(read.order[read.order.indexOf('earnings') + 1], 'power');
  // New cards stay out of a saved layout; the power cards wait after earnings if added.
  for (const id of ['power', 'gpu', 'powerHistory'])
    assert.ok(read.hidden.includes(id), id);
  assert.equal(read.order.at(-1), 'daily');
  // On a phone the power chart is opt-in too.
  const phoneRead = readDashboardLayout(
    JSON.stringify({
      version: 1,
      order: ['balance', 'pulse'],
      hidden: [],
      widths: {},
    }),
    true,
  );
  assert.ok(phoneRead.hidden.includes('powerHistory'));
  // Packed, the migrated layout has no holes.
  const heights = Object.fromEntries(
    read.order.map((id, i) => [id, 80 + i * 37]),
  );
  assertPacked(
    placeDashboard(read, desktop, heights).placements,
    desktop,
    DASHBOARD_ROW_SNAP,
  );
});

test('saved layouts with columns round-trip, and older builds can still read them', () => {
  const layout = defaultDashboardLayout(false);
  layout.hidden = [...layout.order];
  layout.widths.optimizer = 'full';
  layout.columns.daily = 2;
  layout.order.reverse();
  const raw = serializeDashboardLayout(layout);
  assert.deepEqual(readDashboardLayout(raw, false), layout);
  // Same version and fields as before; columns is only an addition.
  const parsed = JSON.parse(raw);
  assert.equal(parsed.version, 1);
  assert.ok(Array.isArray(parsed.order) && Array.isArray(parsed.hidden));
  assert.equal(typeof parsed.widths, 'object');
});

test('a card added in an update appears after its default predecessor in saved layouts', () => {
  const saved = JSON.stringify({
    version: 1,
    order: ['pulse', 'optimizer', 'balance', 'daily'],
    hidden: [],
    widths: {},
  });
  const order = readDashboardLayout(saved, false).order;
  assert.equal(order[order.indexOf('lifetime') + 1], 'demand');
  assert.equal(order.length, dashboardWidgets.length);
});

test('every dashboard card has a renderer on Overview', () => {
  const page = fs.readFileSync(
    new URL('../app/page.tsx', import.meta.url),
    'utf8',
  );
  // Edit layout is kept for 1.62: the home renders every saved card, under the same ids.
  assert.match(page, /<EarningsLayout/);
  for (const w of dashboardWidgets)
    assert.match(page, new RegExp(`case '${w.id}':`), `${w.id} has no case`);
});

test('a saved layout is unchanged after the upgrade: same cards, order, widths and columns', () => {
  // Saves from beta 49 and earlier, desktop and phone, as the old editor wrote them.
  for (const [mobile, old] of [
    [
      false,
      {
        version: 1,
        order: [
          'balance',
          'lifetime',
          'throughput',
          'requests',
          'pulse',
          'optimizer',
          'demand',
          'earnings',
          'daily',
        ],
        hidden: ['requests'],
        widths: {
          balance: 'compact',
          lifetime: 'compact',
          throughput: 'compact',
          requests: 'compact',
          pulse: 'half',
          optimizer: 'half',
          demand: 'full',
          earnings: 'full',
          daily: 'half',
        },
      },
    ],
    [
      true,
      {
        version: 1,
        order: [
          'pulse',
          'balance',
          'lifetime',
          'throughput',
          'requests',
          'optimizer',
          'demand',
          'earnings',
          'daily',
        ],
        hidden: ['requests', 'earnings'],
        widths: {},
      },
    ],
  ]) {
    const grid = dashboardGrid(mobile);
    const read = readDashboardLayout(JSON.stringify(old), mobile);
    const shown = (layout) =>
      layout.order.filter((id) => !layout.hidden.includes(id));
    // Exactly the cards that were on screen, in the same order, at the same widths; only
    // the two money tiles leave (the hero carries the balance; Andrew, Oct 6 round 3) and
    // Earnings history (Charts has it; revision 5, Andrew Oct 6).
    const oldShown = old.order.filter(
      (id) =>
        !old.hidden.includes(id) &&
        id !== 'balance' &&
        id !== 'lifetime' &&
        id !== 'earnings',
    );
    assert.deepEqual(shown(read), oldShown);
    for (const id of old.order)
      assert.equal(
        read.widths[id],
        old.widths[id] ?? defaultDashboardLayout(mobile).widths[id],
      );
    // In the same columns the old row-by-row grid gave them.
    const oldColumns = flowColumns(
      oldShown.map((id) => ({
        id,
        span: widgetSpan(id, read.widths[id], grid),
      })),
      grid.cols,
    );
    for (const id of oldShown)
      assert.equal(read.columns[id], oldColumns[id], id);
    // No new card appears, the power chart included.
    for (const id of ['power', 'gpu', 'powerHistory'])
      assert.ok(read.hidden.includes(id), `${id} hidden`);
    // Saving it again and reading it back changes nothing.
    assert.deepEqual(
      readDashboardLayout(serializeDashboardLayout(read), mobile),
      read,
    );
  }
  // Without a saved layout (a new install, or never customised): the power chart is opt-in
  // on desktops and phones (TRIM-UI).
  assert.ok(readDashboardLayout(null, false).hidden.includes('powerHistory'));
  assert.ok(readDashboardLayout(null, true).hidden.includes('powerHistory'));
});

test('a save from the round 4 test build gets Model demand back above Earnings history, tiles still off', () => {
  // Andrew's Mac, Oct 6 16:36 (overview 4): Earnings history moved up under the hero, the
  // Reliability card on Overview, the stat tiles and Models now hidden.
  const round4 = JSON.stringify({
    version: 1,
    overview: 4,
    order: ['balance', 'lifetime', 'throughput', 'requests', 'pulse', 'daily', 'earnings', 'demand', 'reliability', 'power', 'gpu', 'powerHistory', 'optimizer'],
    hidden: ['power', 'gpu', 'powerHistory', 'balance', 'lifetime', 'throughput', 'optimizer', 'requests'],
    widths: { pulse: 'half', daily: 'half', demand: 'full', earnings: 'full', optimizer: 'half' },
    columns: { pulse: 0, daily: 2, demand: 0, earnings: 0, optimizer: 0 },
  });
  const read = readDashboardLayout(round4, false);
  const shown = read.order.filter((id) => !read.hidden.includes(id));
  // Earnings history sits back after Model demand, and leaves Overview (revision 5).
  assert.deepEqual(shown, ['pulse', 'daily', 'demand']);
  assert.equal(read.order.indexOf('earnings'), read.order.indexOf('demand') + 1);
  assert.ok(!read.order.includes('reliability'));
  // Saved again: the current revision, not round 4's, so a later arrangement is the
  // person's own and stays.
  const again = serializeDashboardLayout(read);
  assert.equal(JSON.parse(again).overview, OVERVIEW_REVISION);
  const moved = {
    ...read,
    order: [...read.order],
    hidden: read.hidden.filter((id) => id !== 'earnings'),
  };
  moved.order.splice(moved.order.indexOf('earnings'), 1);
  moved.order.splice(moved.order.indexOf('demand'), 0, 'earnings');
  const kept = readDashboardLayout(serializeDashboardLayout(moved), false);
  assert.ok(kept.order.indexOf('earnings') < kept.order.indexOf('demand'));
  assert.ok(!kept.hidden.includes('earnings'));
});

test('Earnings history leaves Overview once (revision 5); Edit layout can bring it back', () => {
  // Andrew's Overview, Oct 6: a save from before beta 55 carried the card over, though the
  // default has hidden it since (Charts has it).
  for (const mobile of [false, true]) {
    const old = JSON.stringify({
      version: 1,
      order: ['pulse', 'demand', 'earnings', 'daily', 'optimizer'],
      hidden: [],
      widths: { earnings: 'full', optimizer: 'half' },
    });
    const read = readDashboardLayout(old, mobile);
    assert.ok(read.hidden.includes('earnings'), 'hidden once');
    // Nothing else the person arranged changes: Models now stays shown, the order holds.
    assert.ok(!read.hidden.includes('optimizer'));
    assert.deepEqual(
      read.order.filter((id) => !read.hidden.includes(id)),
      ['pulse', 'demand', 'daily', 'optimizer'],
    );
    assert.equal(read.widths.earnings, 'full');
    // Saves from the round 4 build (3, 4) and any other older revision hide it too.
    for (const overview of [1, 2, 3, 4, OVERVIEW_REVISION - 1, '5', null]) {
      const blob = JSON.stringify({ ...JSON.parse(old), overview });
      assert.ok(
        readDashboardLayout(blob, mobile).hidden.includes('earnings'),
        `overview ${overview}`,
      );
    }
    // Every save carries the current revision; one made after this with the card added back
    // from Edit layout is left alone.
    const shown = { ...read, hidden: read.hidden.filter((id) => id !== 'earnings') };
    const saved = serializeDashboardLayout(shown);
    assert.equal(JSON.parse(saved).overview, OVERVIEW_REVISION);
    assert.deepEqual(readDashboardLayout(saved, mobile), shown);
    // A later revision's save is left alone too (an older build reading a newer save).
    const newer = JSON.stringify({ ...JSON.parse(saved), overview: OVERVIEW_REVISION + 1 });
    assert.ok(!readDashboardLayout(newer, mobile).hidden.includes('earnings'));
    // Saved after the migration with the card still off: stays off, nothing else moves.
    const off = serializeDashboardLayout(read);
    assert.deepEqual(readDashboardLayout(off, mobile), read);
  }
  // The default never showed it; a fresh layout reads back unchanged.
  for (const mobile of [false, true]) {
    const fresh = defaultDashboardLayout(mobile);
    assert.ok(fresh.hidden.includes('earnings'));
    assert.deepEqual(
      readDashboardLayout(serializeDashboardLayout(fresh), mobile),
      fresh,
    );
  }
});
