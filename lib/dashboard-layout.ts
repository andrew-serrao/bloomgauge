export const dashboardWidgets = [
  { id: 'balance', title: 'Balance', tile: true },
  { id: 'lifetime', title: 'Lifetime', tile: true },
  { id: 'throughput', title: 'Output throughput', tile: true },
  { id: 'requests', title: 'Session requests', tile: true },
  { id: 'power', title: 'Power draw', tile: true },
  { id: 'gpu', title: 'GPU use', tile: true },
  { id: 'pulse', title: 'Live earnings & traffic', tile: false },
  { id: 'optimizer', title: 'Models now', tile: false },
  { id: 'demand', title: 'Model demand', tile: false },
  { id: 'earnings', title: 'Earnings history', tile: false },
  { id: 'daily', title: 'Daily earnings', tile: false },
  { id: 'powerHistory', title: 'Power history', tile: false },
] as const;
export type DashboardWidgetId = (typeof dashboardWidgets)[number]['id'];
export type DashboardWidth = 'compact' | 'half' | 'full';
/**
 * `order` is the stacking order: a card sits below every earlier card that shares one of its
 * columns. `columns` is each card's first column on the profile's own grid (four columns on a
 * desktop, two on a phone). Saves from before columns existed are read as the columns their
 * cards used to occupy (flowColumns).
 */
export type DashboardLayout = {
  order: DashboardWidgetId[];
  hidden: DashboardWidgetId[];
  widths: Record<DashboardWidgetId, DashboardWidth>;
  columns: Record<DashboardWidgetId, number>;
};
/**
 * v2 (beta 55, TRIM-UI): the first page is Earnings/Pulse, Model demand and Your earning
 * days; everything else is one tap away or added from Edit layout. Layouts saved under the
 * v1 key keep the old page, so a new key gives everyone the lighter page once.
 */
export const dashboardLayoutKey = (mobile: boolean) =>
  `bloom.earnings-layout.v2.${mobile ? 'phone' : 'desktop'}`;
/** Where layouts saved before beta 55 live. */
export const legacyDashboardLayoutKey = (mobile: boolean) =>
  `bloom.earnings-layout.v1.${mobile ? 'phone' : 'desktop'}`;
/** Shown once when a pre-beta-55 layout is carried over instead of the lighter default,
 * with [Use it] (the default layout, saved) and [Keep mine]. */
export const LAYOUT_KEPT_MESSAGE = 'New, lighter Overview available.';
/**
 * The layout to show: the v2 save, else a v1 save carried over as it was (cards added since
 * stay hidden, as readDashboardLayout does), else the new default. `migrated` says a v1 save
 * was carried over, so the editor can save it under the v2 key and say so once.
 */
export function loadDashboardLayout(
  v2: string | null,
  v1: string | null,
  mobile: boolean,
): { layout: DashboardLayout; migrated: boolean } {
  if (v2) return { layout: readDashboardLayout(v2, mobile), migrated: false };
  if (v1) {
    const layout = readDashboardLayout(v1, mobile);
    // An unreadable v1 blob falls back to the default: nothing to carry over.
    const migrated =
      serializeDashboardLayout(layout) !==
      serializeDashboardLayout(defaultDashboardLayout(mobile));
    return { layout, migrated };
  }
  return { layout: defaultDashboardLayout(mobile), migrated: false };
}

/** Extra stats a person adds from Edit layout: never shown until they choose them. The
 * balance and lifetime tiles (the hero's balance line carries both; Andrew, Oct 6 round 2),
 * the throughput and session tiles, the stacked Earnings chart (Charts has it), the Live
 * optimizer (Models has it) and the power chart live off the first page (TRIM-UI). */
const optInWidgets: DashboardWidgetId[] = [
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
/** The first page, top to bottom: the hero (its balance line stands in for the two money
 * tiles, which stay here for anyone who adds them back), Model demand, the days. */
export const overviewOrder: DashboardWidgetId[] = [
  'pulse',
  'balance',
  'lifetime',
  'demand',
  'daily',
  'throughput',
  'requests',
  'optimizer',
  'earnings',
  'power',
  'gpu',
  'powerHistory',
];
/**
 * The Overview's revision, saved with every layout (`overview`). A layout saved under an older
 * revision, or none, is brought up to it once (readDashboardLayout): the cards in
 * revisionHides hide; everything else the person arranged stays. A layout saved at this
 * revision is left alone, so a card added back from Edit layout keeps its place.
 *   3, 4: the round 4 test build (Andrew's Mac only, Oct 6); round 5 dropped the mark.
 *   5 (beta 56, Andrew Oct 6): Earnings history leaves Overview (Charts has it). The default
 *     has hidden it since beta 55, but older saves carried it over.
 */
export const OVERVIEW_REVISION = 5;
const revisionHides: DashboardWidgetId[] = ['earnings'];
/**
 * Cards added after people had saved layouts. A saved layout never gains them on its own (it
 * looks the same after the update); people add them from Edit layout. New layouts follow the
 * defaults (the power chart shows on desktops).
 */
const notAddedToSavedLayouts: DashboardWidgetId[] = [...optInWidgets];
const isTile = (id: DashboardWidgetId) =>
  dashboardWidgets.find((w) => w.id === id)?.tile === true;

/**
 * The grid on screen. Desktops: four columns (a quarter, half or full card). A narrow desktop
 * window (681–1099 px) shows tiles two to a row and every other card full width, so it places
 * cards by their order only (`flow`). Phones: two columns, a quarter tile is half the phone.
 */
export type DashboardGrid = { cols: number; gap: number; flow: boolean };
export function dashboardGrid(mobile: boolean, narrow = false): DashboardGrid {
  if (mobile) return { cols: 2, gap: 12, flow: false };
  return { cols: 4, gap: 14, flow: narrow };
}
/** How many columns a card spans on this grid (matches the CSS fallback in globals.css). */
export function widgetSpan(
  id: DashboardWidgetId,
  width: DashboardWidth,
  grid: DashboardGrid,
): number {
  const tile = isTile(id);
  if (grid.cols === 2) return tile && width === 'compact' ? 1 : 2;
  if (grid.flow) return !tile || width === 'full' ? grid.cols : 2;
  return width === 'compact' && tile ? 1 : width === 'half' ? 2 : grid.cols;
}

/**
 * The columns CSS grid's row-by-row placement gives cards in this order: each card goes right
 * after the previous one, or starts a new row when it doesn't fit. This is how every layout
 * was drawn before columns were saved, so it reads old saves exactly as people last saw them.
 */
export function flowColumns(
  cards: { id: DashboardWidgetId; span: number }[],
  cols: number,
): Partial<Record<DashboardWidgetId, number>> {
  const out: Partial<Record<DashboardWidgetId, number>> = {};
  let cursor = 0;
  for (const card of cards) {
    const span = Math.min(cols, Math.max(1, card.span));
    if (cursor + span > cols) cursor = 0;
    out[card.id] = cursor;
    cursor = (cursor + span) % cols;
  }
  return out;
}

export type DashboardPlacement = {
  id: DashboardWidgetId;
  /** First column (0-based) and columns spanned. */
  x: number;
  span: number;
  /** Top and height in pixels. */
  y: number;
  h: number;
};

/** Cards whose natural tops are this close line up (a row of tiles one text line apart). */
export const DASHBOARD_ROW_SNAP = 32;

/**
 * Pack the visible cards: each card keeps its column and rises until it meets a card above it
 * in one of its columns (gravity). Cards in other columns never hold it down, so a card below a
 * short neighbour moves up into the space a taller card beside that neighbour leaves. A card
 * with no height (nothing to show) takes no space. A top within DASHBOARD_ROW_SNAP px above
 * another column's edge drops to it, so side-by-side cards stay level when their neighbours
 * above differ by a line of text; bigger gaps are always filled.
 */
export function packDashboard(
  cards: { id: DashboardWidgetId; x: number; span: number }[],
  heights: Partial<Record<DashboardWidgetId, number>>,
  grid: DashboardGrid,
): { placements: DashboardPlacement[]; height: number } {
  const sky = Array<number>(grid.cols).fill(0);
  // Every card's bottom edge so far (plus the gap): where a row can line up.
  const edges: number[] = [];
  const placements = cards.map((card) => {
    const span = Math.min(grid.cols, Math.max(1, Math.round(card.span)));
    const x = Math.min(
      grid.cols - span,
      Math.max(0, Math.round(Number.isFinite(card.x) ? card.x : 0)),
    );
    const natural = Math.max(...sky.slice(x, x + span));
    const level = edges.filter(
      (edge) => edge > natural && edge <= natural + DASHBOARD_ROW_SNAP,
    );
    const y = level.length ? Math.max(...level) : natural;
    const raw = heights[card.id];
    const h =
      typeof raw === 'number' && Number.isFinite(raw) && raw > 0 ? raw : 0;
    if (h > 0) {
      for (let i = x; i < x + span; i++) sky[i] = y + h + grid.gap;
      edges.push(y + h + grid.gap);
    }
    return { id: card.id, x, span, y, h };
  });
  const bottom = Math.max(0, ...sky);
  return { placements, height: bottom > 0 ? bottom - grid.gap : 0 };
}

/** The visible cards with the column and span they take on this grid, in stacking order. */
export function gridCards(layout: DashboardLayout, grid: DashboardGrid) {
  const visible = layout.order.filter((id) => !layout.hidden.includes(id));
  const spans = visible.map((id) => ({
    id,
    span: widgetSpan(id, layout.widths[id], grid),
  }));
  const flow = grid.flow ? flowColumns(spans, grid.cols) : null;
  return spans.map((c) => ({
    ...c,
    x: flow ? (flow[c.id] ?? 0) : (layout.columns[c.id] ?? 0),
  }));
}

/** Pack a layout. Before cards are measured each counts as 100 px, so the stacking order
 * still holds for moves. */
export function placeDashboard(
  layout: DashboardLayout,
  grid: DashboardGrid,
  heights?: Partial<Record<DashboardWidgetId, number>> | null,
) {
  const cards = gridCards(layout, grid);
  const known =
    heights ?? Object.fromEntries(cards.map((c) => [c.id, 100] as const));
  return packDashboard(cards, known, grid);
}

function defaultColumns(
  order: DashboardWidgetId[],
  hidden: DashboardWidgetId[],
  widths: DashboardLayout['widths'],
  mobile: boolean,
): DashboardLayout['columns'] {
  const grid = dashboardGrid(mobile);
  const span = (id: DashboardWidgetId) => ({
    id,
    span: widgetSpan(id, widths[id], grid),
  });
  // Visible cards where CSS placed them; hidden ones where they would sit if shown.
  const all = flowColumns(order.map(span), grid.cols);
  const shown = flowColumns(
    order.filter((id) => !hidden.includes(id)).map(span),
    grid.cols,
  );
  return Object.fromEntries(
    dashboardWidgets.map((w) => [w.id, shown[w.id] ?? all[w.id] ?? 0]),
  ) as DashboardLayout['columns'];
}

export function defaultDashboardLayout(mobile: boolean): DashboardLayout {
  const order: DashboardWidgetId[] = [...overviewOrder];
  const hidden: DashboardWidgetId[] = [...optInWidgets];
  const widths = Object.fromEntries(
    dashboardWidgets.map((w) => [
      w.id,
      w.id === 'balance' || w.id === 'lifetime'
        ? mobile
          ? 'compact'
          : 'half'
        : w.tile
          ? 'compact'
          : w.id === 'optimizer'
            ? 'half'
            : 'full',
    ]),
  ) as DashboardLayout['widths'];
  return {
    order,
    hidden,
    widths,
    columns: defaultColumns(order, hidden, widths, mobile),
  };
}
export function readDashboardLayout(
  raw: string | null,
  mobile: boolean,
): DashboardLayout {
  const defaults = defaultDashboardLayout(mobile);
  if (!raw || raw.length > 10000) return defaults;
  try {
    const value: unknown = JSON.parse(raw);
    if (
      !value ||
      typeof value !== 'object' ||
      (value as { version?: unknown }).version !== 1
    )
      return defaults;
    const data = value as {
      order?: unknown;
      hidden?: unknown;
      widths?: unknown;
      columns?: unknown;
    };
    const validId = (id: unknown): id is DashboardWidgetId =>
      dashboardWidgets.some((w) => w.id === id);
    const order = Array.isArray(data.order)
      ? [...new Set(data.order.filter(validId))]
      : defaults.order;
    const hidden = Array.isArray(data.hidden)
      ? [...new Set(data.hidden.filter(validId))]
      : defaults.hidden;
    // The money tiles leave every Overview once the hero carries the balance (Andrew, Oct 6
    // round 3: the saved layout kept "that redundant and massive bar"). A layout saved after
    // that with a tile deliberately shown says so (`moneyTiles: 'kept'`) and keeps it.
    if ((data as { moneyTiles?: unknown }).moneyTiles !== 'kept')
      for (const id of moneyTiles) if (!hidden.includes(id)) hidden.push(id);
    const widths = { ...defaults.widths };
    if (data.widths && typeof data.widths === 'object') {
      for (const w of dashboardWidgets) {
        const width = (data.widths as Record<string, unknown>)[w.id];
        if (
          width === 'full' ||
          width === 'half' ||
          (w.tile && width === 'compact')
        )
          widths[w.id] = width;
      }
    }
    // A card added in an update lands after its default predecessor, not at the end, and
    // starts hidden when it's one people opt into or one that came after saved layouts.
    const merged = [...order];
    defaults.order.forEach((id, index) => {
      if (merged.includes(id)) return;
      const before = defaults.order
        .slice(0, index)
        .reverse()
        .find((prev) => merged.includes(prev));
      merged.splice(before ? merged.indexOf(before) + 1 : 0, 0, id);
      if (
        (defaults.hidden.includes(id) || notAddedToSavedLayouts.includes(id)) &&
        !hidden.includes(id)
      )
        hidden.push(id);
    });
    // An older revision's save: the cards the first page dropped since hide, once. A save at
    // this revision is the person's own arrangement and stays.
    const revision = (data as { overview?: unknown }).overview;
    if (!(typeof revision === 'number' && revision >= OVERVIEW_REVISION))
      for (const id of revisionHides) if (!hidden.includes(id)) hidden.push(id);
    // A save from the Overview round 4 test build (`overview` 3 or 4; Andrew's Mac only,
    // Oct 6) had Earnings history moved up under the hero. Round 5 puts it back after Model
    // demand, where it sat before (Andrew: "back to its original view, as it was yesterday").
    // The next save carries the current revision, so a later arrangement stays.
    if (
      (revision === 3 || revision === 4) &&
      merged.includes('earnings') &&
      merged.includes('demand')
    ) {
      merged.splice(merged.indexOf('earnings'), 1);
      merged.splice(merged.indexOf('demand') + 1, 0, 'earnings');
    }
    // Columns: saved ones, else where the card sat in the old row-by-row grid.
    const flow = defaultColumns(merged, hidden, widths, mobile);
    const cols = dashboardGrid(mobile).cols;
    const saved =
      data.columns && typeof data.columns === 'object'
        ? (data.columns as Record<string, unknown>)
        : {};
    const columns = Object.fromEntries(
      dashboardWidgets.map((w) => {
        const x = saved[w.id];
        return [
          w.id,
          Number.isInteger(x) && (x as number) >= 0 && (x as number) < cols
            ? x
            : flow[w.id],
        ];
      }),
    ) as DashboardLayout['columns'];
    return { order: merged, hidden, widths, columns };
  } catch {
    return defaults;
  }
}
/** The Balance and Lifetime tiles: the hero's balance line stands in for both. */
export const moneyTiles: DashboardWidgetId[] = ['balance', 'lifetime'];
export function serializeDashboardLayout(layout: DashboardLayout) {
  const kept = moneyTiles.some((id) => !layout.hidden.includes(id));
  return JSON.stringify({
    version: 1,
    overview: OVERVIEW_REVISION,
    ...(kept ? { moneyTiles: 'kept' } : {}),
    ...layout,
  });
}
/** Put `id` right before (or after) `target` in the order (`null`: at the end). */
function placeBeside(
  layout: DashboardLayout,
  id: DashboardWidgetId,
  target: DashboardWidgetId | null,
  after = false,
): DashboardLayout {
  const order = layout.order.filter((x) => x !== id);
  const at = target ? order.indexOf(target) : -1;
  if (at < 0) order.push(id);
  else order.splice(after ? at + 1 : at, 0, id);
  return order.every((x, i) => x === layout.order[i])
    ? layout
    : { ...layout, order };
}

/**
 * Restack the visible cards by a vertical key (default: where each card sits now), then left
 * to right. Cards that share a column always keep their relative order unless one of them is
 * given a new key, so only the moved card changes place, and the saved order reads top to
 * bottom like the screen. Hidden cards keep their slots.
 */
function restack(
  layout: DashboardLayout,
  placements: DashboardPlacement[],
  keys: Partial<Record<DashboardWidgetId, number>>,
  columns: DashboardLayout['columns'],
): DashboardLayout {
  const visible = layout.order.filter((id) => !layout.hidden.includes(id));
  if (
    visible.length !== placements.length ||
    placements.some((p) => !visible.includes(p.id))
  )
    return layout;
  const queue = placements
    .map((p, i) => ({
      id: p.id,
      key: keys[p.id] ?? p.y,
      x: columns[p.id] ?? p.x,
      i,
    }))
    .sort((a, b) => a.key - b.key || a.x - b.x || a.i - b.i)
    .map((c) => c.id);
  const order = layout.order.map((id) =>
    layout.hidden.includes(id) ? id : queue.shift()!,
  );
  const same =
    order.every((x, i) => x === layout.order[i]) &&
    dashboardWidgets.every((w) => columns[w.id] === layout.columns[w.id]);
  return same ? layout : { ...layout, order, columns };
}

export type DashboardMove = 'up' | 'down' | 'left' | 'right';
const overlap = (
  a: { x: number; span: number },
  b: { x: number; span: number },
) => a.x < b.x + b.span && b.x < a.x + a.span;

/** The card `id` would move past: the nearest one above or below it in its columns. */
function blocker(
  placements: DashboardPlacement[],
  id: DashboardWidgetId,
  direction: 'up' | 'down',
) {
  const at = placements.findIndex((p) => p.id === id);
  if (at < 0) return null;
  const card = placements[at];
  const near = (
    direction === 'up' ? placements.slice(0, at) : placements.slice(at + 1)
  ).filter((p) => p.h > 0 && overlap(p, card));
  if (!near.length) return null;
  return direction === 'up'
    ? near.reduce((a, b) => (b.y + b.h >= a.y + a.h ? b : a))
    : near.reduce((a, b) => (b.y < a.y ? b : a));
}

/** The card right beside `card` in the same row (same top), if any. */
function sameRowNeighbour(
  placements: DashboardPlacement[],
  card: DashboardPlacement,
  direction: 'left' | 'right',
) {
  return (
    placements.find(
      (p) =>
        p.id !== card.id &&
        p.h > 0 &&
        Math.abs(p.y - card.y) < 1 &&
        (direction === 'left'
          ? p.x + p.span === card.x
          : p.x === card.x + card.span),
    ) ?? null
  );
}

/** Whether a move can change anything: a card to pass, or a column to move into. */
export function canMoveWidget(
  layout: DashboardLayout,
  id: DashboardWidgetId,
  direction: DashboardMove,
  placements: DashboardPlacement[],
  grid: DashboardGrid,
): boolean {
  const at = placements.findIndex((p) => p.id === id);
  if (at < 0 || layout.hidden.includes(id)) return false;
  const card = placements[at];
  if (direction === 'up' || direction === 'down')
    return blocker(placements, id, direction) !== null;
  if (card.span >= grid.cols) return false;
  if (grid.flow)
    return direction === 'left' ? at > 0 : at < placements.length - 1;
  return direction === 'left' ? card.x > 0 : card.x + card.span < grid.cols;
}

/**
 * Move a card one step. Up and down: past the nearest card above or below it in its columns (a
 * half card below a full-width one goes above it, into the row beside whatever is up there).
 * Left and right: trade places with the card beside it in the same row, or slide into empty
 * columns (a quarter tile one column, a half card to the other half). On a narrow window, where
 * cards are placed by order alone, every move swaps with the card before or after it.
 */
export function moveWidget(
  layout: DashboardLayout,
  id: DashboardWidgetId,
  direction: DashboardMove,
  placements: DashboardPlacement[],
  grid: DashboardGrid,
): DashboardLayout {
  if (!canMoveWidget(layout, id, direction, placements, grid)) return layout;
  const card = placements.find((p) => p.id === id)!;
  if (direction === 'up' || direction === 'down') {
    const past = blocker(placements, id, direction)!;
    if (grid.flow)
      return placeBeside(layout, id, past.id, direction === 'down');
    // Just above the card it passes (or just below): everything sharing a column with it
    // keeps its place relative to that card.
    return restack(
      layout,
      placements,
      { [id]: past.y + (direction === 'up' ? -0.5 : 0.5) },
      layout.columns,
    );
  }
  if (grid.flow) {
    const at = placements.indexOf(card);
    const other = placements[direction === 'left' ? at - 1 : at + 1];
    return placeBeside(layout, id, other.id, direction === 'right');
  }
  const columns = { ...layout.columns };
  const neighbour = sameRowNeighbour(placements, card, direction);
  if (neighbour) {
    // Trade places: both keep their widths and their row.
    if (direction === 'left') {
      columns[id] = neighbour.x;
      columns[neighbour.id] = neighbour.x + card.span;
    } else {
      columns[neighbour.id] = card.x;
      columns[id] = card.x + neighbour.span;
    }
  } else {
    const step = card.span;
    columns[id] = Math.min(
      grid.cols - card.span,
      Math.max(0, card.x + (direction === 'left' ? -step : step)),
    );
  }
  return restack(layout, placements, {}, columns);
}

/**
 * Drop a dragged card with its top at `y` px over column `col`. `placements`: the layout packed
 * without the dragged card. The card lands above every card in its new columns whose middle is
 * below the drop point, so it can go into any empty space, including the space under a short
 * card beside a tall one.
 */
export function dropWidget(
  layout: DashboardLayout,
  id: DashboardWidgetId,
  drop: { col: number; y: number },
  placements: DashboardPlacement[],
  grid: DashboardGrid,
  height = 1,
): DashboardLayout {
  if (layout.hidden.includes(id) || !layout.order.includes(id)) return layout;
  const others = placements.filter((p) => p.id !== id);
  if (grid.flow) {
    const before = others.find(
      (p) =>
        p.y + p.h / 2 > drop.y ||
        (drop.y >= p.y && drop.y < p.y + p.h && drop.col < p.x + p.span / 2),
    );
    return placeBeside(layout, id, before?.id ?? null);
  }
  const span = widgetSpan(id, layout.widths[id], grid);
  const x = Math.min(grid.cols - span, Math.max(0, Math.round(drop.col)));
  const below = others.filter(
    (p) => p.h > 0 && overlap(p, { x, span }) && p.y + p.h / 2 > drop.y,
  );
  const key = below.length
    ? Math.min(...below.map((p) => p.y)) - 0.5
    : Number.POSITIVE_INFINITY;
  // The others where they are, the dragged card at its key.
  const visible = layout.order.filter((v) => !layout.hidden.includes(v));
  const cards = visible.map(
    (v) =>
      (v === id
        ? { id, x, span, y: key, h: height }
        : others.find((p) => p.id === v)) ?? null,
  );
  if (cards.some((c) => c === null)) return layout;
  return restack(
    layout,
    cards as DashboardPlacement[],
    { [id]: key },
    { ...layout.columns, [id]: x },
  );
}

/**
 * After a width change: put the card in the column where it sits highest, keeping its place in
 * the stacking order (ties keep its column, then the leftmost). A card made half width beside a
 * tall card goes up into the space under the shorter one instead of below the tall one.
 */
export function fitWidgetColumn(
  layout: DashboardLayout,
  id: DashboardWidgetId,
  grid: DashboardGrid,
  heights?: Partial<Record<DashboardWidgetId, number>> | null,
): DashboardLayout {
  if (grid.flow || layout.hidden.includes(id)) return layout;
  const span = widgetSpan(id, layout.widths[id], grid);
  const current = Math.min(
    grid.cols - span,
    Math.max(0, Math.round(layout.columns[id] ?? 0)),
  );
  const candidates = [current];
  for (let x = 0; x + span <= grid.cols; x += span === 1 ? 1 : span)
    if (x !== current) candidates.push(x);
  let best = current,
    top = Number.POSITIVE_INFINITY;
  for (const x of candidates) {
    const trial = { ...layout, columns: { ...layout.columns, [id]: x } };
    const y = placeDashboard(trial, grid, heights).placements.find(
      (p) => p.id === id,
    )!.y;
    if (y < top - 0.5) {
      best = x;
      top = y;
    }
  }
  const columns = { ...layout.columns, [id]: best };
  const fitted = { ...layout, columns };
  return restack(
    fitted,
    placeDashboard(fitted, grid, heights).placements,
    {},
    columns,
  );
}

/** More › Settings → Edit layout: EarningsLayout (on Overview) starts editing on this event. */
export const LAYOUT_EDIT_EVENT = 'bloom:edit-layout';
export function requestLayoutEdit() {
  window.dispatchEvent(new Event(LAYOUT_EDIT_EVENT));
}
