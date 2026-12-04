'use client';
import {
  memo,
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  useSyncExternalStore,
  type CSSProperties,
  type ReactNode,
} from 'react';
import { flushSync } from 'react-dom';
import {
  ArrowDown,
  ArrowLeft,
  ArrowRight,
  ArrowUp,
  Ellipsis,
  GripVertical,
  RotateCcw,
  X,
} from 'lucide-react';
import {
  canMoveWidget,
  dashboardGrid,
  dashboardWidgets,
  dashboardLayoutKey,
  defaultDashboardLayout,
  legacyDashboardLayoutKey,
  loadDashboardLayout,
  LAYOUT_KEPT_MESSAGE,
  dropWidget,
  fitWidgetColumn,
  moveWidget,
  placeDashboard,
  readDashboardLayout,
  serializeDashboardLayout,
  type DashboardGrid,
  type DashboardLayout,
  type DashboardMove,
  type DashboardPlacement,
  type DashboardWidgetId,
  type DashboardWidth,
  LAYOUT_EDIT_EVENT,
} from '@/lib/dashboard-layout';
import { ScreenActivityBoundary, useAppNavigation } from './app-navigation';
import { TestMyMac } from './nudge-key';
import { TourMenuItem } from './tour';
import { countFeature } from '@/lib/feature-counts';

/** Anonymous feature counts for a saved layout: saved, and any card shown that was hidden
 * (Power draw, GPU use and Power history also as power widgets). */
function countLayoutSaved(before: DashboardLayout, after: DashboardLayout) {
  countFeature('action.layout_saved');
  const added = before.hidden.filter((id) => !after.hidden.includes(id));
  if (added.length) countFeature('action.widget_added');
  if (added.some((id) => ['power', 'gpu', 'powerHistory'].includes(id)))
    countFeature('action.power_widget_added');
}

// A desktop window this narrow shows tiles two to a row and other cards full width (globals.css).
const narrowQuery = '(max-width: 1099px)';
const subscribeNarrow = (listener: () => void) => {
  const query = window.matchMedia(narrowQuery);
  query.addEventListener('change', listener);
  return () => query.removeEventListener('change', listener);
};
const narrowSnapshot = () => window.matchMedia(narrowQuery).matches;

type Heights = Partial<Record<DashboardWidgetId, number>>;
const sameHeights = (a: Heights, b: Heights) =>
  dashboardWidgets.every((w) => a[w.id] === b[w.id]);

/** Where a packed card sits: its columns as a share of the grid width, its top in pixels. */
function placedStyle(
  p: DashboardPlacement,
  grid: DashboardGrid,
): CSSProperties {
  const column = `((100% - ${(grid.cols - 1) * grid.gap}px) / ${grid.cols})`;
  return {
    top: p.y,
    left: `calc(${column} * ${p.x} + ${p.x * grid.gap}px)`,
    width: `calc(${column} * ${p.span} + ${(p.span - 1) * grid.gap}px)`,
  };
}

const moveIcons = {
  up: ArrowUp,
  down: ArrowDown,
  left: ArrowLeft,
  right: ArrowRight,
} as const;
const arrowKeys: Record<string, DashboardMove> = {
  ArrowUp: 'up',
  ArrowDown: 'down',
  ArrowLeft: 'left',
  ArrowRight: 'right',
};

/** `embedded`: the page's embed is on, so the `card` of EarningsEmbed shows inside `into` and
 * not as a card of its own. */
export type RenderWidget = (
  id: DashboardWidgetId,
  visible: boolean,
  embedded: boolean,
) => ReactNode;

// The card itself only re-renders when the page does, not when the layout repacks.
const WidgetBody = memo(function WidgetBody({
  id,
  shown,
  embedded,
  render,
}: {
  id: DashboardWidgetId;
  shown: boolean;
  embedded: boolean;
  render: RenderWidget;
}) {
  return (
    <ScreenActivityBoundary active={shown}>
      {render(id, shown, embedded)}
    </ScreenActivityBoundary>
  );
});

/** While `hide` has nothing of its own to show, `into` takes the whole row (not editing). */
export type DashboardFold = {
  hide: DashboardWidgetId;
  into: DashboardWidgetId;
};

/** While both cards are shown (not editing), `card` is drawn inside `into` (the page does it,
 * `render`'s third argument says so) and leaves the grid: Your earning days under the Pulse's
 * bars (1.64). Editing shows every card where the person put it. */
export type DashboardEmbed = {
  card: DashboardWidgetId;
  into: DashboardWidgetId;
};

export function EarningsLayout({
  render,
  fold = null,
  embed = null,
}: {
  render: RenderWidget;
  fold?: DashboardFold | null;
  embed?: DashboardEmbed | null;
}) {
  const { mobile } = useAppNavigation();
  const drafts = useRef<
    Partial<Record<'phone' | 'desktop', DashboardLayout | null>>
  >({});
  const profile = mobile ? 'phone' : 'desktop';
  return (
    <LayoutEditor
      key={profile}
      mobile={mobile}
      render={render}
      fold={fold}
      embed={embed}
      initialDraft={drafts.current[profile] ?? null}
      onDraftChange={(value) => {
        drafts.current[profile] = value;
      }}
    />
  );
}

type Drag = {
  id: DashboardWidgetId;
  x: number;
  y: number;
  moved: boolean;
  /** Where in the card it was grabbed: columns from its left edge, pixels from its top. */
  grabCol: number;
  grabY: number;
  base: DashboardLayout;
  /** The base layout packed without the dragged card (filled on the first move). */
  without: DashboardPlacement[] | null;
  height: number;
  /** The layout it would drop into now (null: where it started). */
  next: DashboardLayout | null;
};

function LayoutEditor({
  mobile,
  render,
  fold,
  embed,
  initialDraft,
  onDraftChange,
}: {
  mobile: boolean;
  render: RenderWidget;
  fold: DashboardFold | null;
  embed: DashboardEmbed | null;
  initialDraft: DashboardLayout | null;
  onDraftChange: (value: DashboardLayout | null) => void;
}) {
  const [saved, setSaved] = useState(() => defaultDashboardLayout(mobile));
  const [draft, setDraftState] = useState<DashboardLayout | null>(initialDraft);
  function setDraft(value: DashboardLayout | null) {
    setDraftState(value);
    onDraftChange(value);
  }
  const [message, setMessage] = useState('');
  // A pre-beta-55 layout was carried over: offer the lighter default once.
  const [kept, setKept] = useState(false);
  // More › Settings → Edit layout (beta 56): start editing when Overview shows.
  useEffect(() => {
    const edit = () => {
      setDraft(saved);
      setMessage('Editing layout. Move, resize, add or hide cards.');
    };
    window.addEventListener(LAYOUT_EDIT_EVENT, edit);
    return () => window.removeEventListener(LAYOUT_EDIT_EVENT, edit);
  });
  const [dragging, setDragging] = useState<DashboardWidgetId | null>(null);
  const [preview, setPreview] = useState<DashboardLayout | null>(null);
  const [heights, setHeights] = useState<Heights | null>(null);
  const pointer = useRef<Drag | null>(null);
  const refocus = useRef<{ id: DashboardWidgetId; control: string } | null>(
    null,
  );
  const toolbar = useRef<HTMLButtonElement>(null);
  const menu = useRef<HTMLDetailsElement>(null);
  const gridRef = useRef<HTMLDivElement>(null);
  const nodes = useRef(new Map<DashboardWidgetId, HTMLDivElement>());
  const observer = useRef<ResizeObserver | null>(null);
  const narrow = useSyncExternalStore(
    subscribeNarrow,
    narrowSnapshot,
    () => false,
  );
  const { cols, gap, flow } = dashboardGrid(mobile, !mobile && narrow);
  const grid = useMemo(() => ({ cols, gap, flow }), [cols, gap, flow]);
  const layout = draft ?? saved,
    editing = draft !== null;
  // The fold (Lifetime into Balance while they're equal) applies to the page, never to the
  // editor, which shows and places every card the person chose.
  const folded =
    !editing &&
    fold &&
    !layout.hidden.includes(fold.hide) &&
    !layout.hidden.includes(fold.into)
      ? fold
      : null;
  const embedded =
    !editing &&
    !!embed &&
    !layout.hidden.includes(embed.card) &&
    !layout.hidden.includes(embed.into);
  const shownLayout = useMemo(() => {
    let base = preview ?? layout;
    if (folded)
      base = {
        ...base,
        hidden: [...base.hidden, folded.hide],
        widths: { ...base.widths, [folded.into]: 'full' as const },
      };
    if (embedded && embed)
      base = { ...base, hidden: [...base.hidden, embed.card] };
    return base;
  }, [preview, layout, folded, embedded, embed]);
  const visible = layout.order.filter((id) => !layout.hidden.includes(id));
  // Packed with measured heights once the cards have been laid out; until then (and when
  // ResizeObserver is missing) CSS grid places them, and moves use the stacking order alone.
  const packed = useMemo(
    () => placeDashboard(shownLayout, grid, heights),
    [shownLayout, grid, heights],
  );
  const current = useMemo(
    () =>
      preview
        ? placeDashboard(layout, grid, heights).placements
        : packed.placements,
    [preview, layout, grid, heights, packed],
  );
  const placed = new Map(packed.placements.map((p) => [p.id, p]));

  const measure = useCallback((sync: boolean) => {
    const el = gridRef.current;
    // Off screen (display: none): keep the last heights rather than packing zeros.
    if (!el || el.getClientRects().length === 0) return;
    const next: Heights = {};
    for (const [id, node] of nodes.current)
      next[id] = node.hidden ? 0 : node.offsetHeight;
    const apply = () =>
      setHeights((prev) => (prev && sameHeights(prev, next) ? prev : next));
    if (sync) flushSync(apply);
    else apply();
  }, []);
  const nodeRefs = useMemo(
    () =>
      Object.fromEntries(
        dashboardWidgets.map((w) => [
          w.id,
          (node: HTMLDivElement | null) => {
            const old = nodes.current.get(w.id);
            if (old && old !== node) observer.current?.unobserve(old);
            if (node) {
              nodes.current.set(w.id, node);
              observer.current?.observe(node);
            } else nodes.current.delete(w.id);
          },
        ]),
      ) as Record<DashboardWidgetId, (node: HTMLDivElement | null) => void>,
    [],
  );
  useEffect(() => {
    if (typeof ResizeObserver === 'undefined') return;
    // Runs before paint, so a card that grows pushes the ones below it in the same frame.
    const ro = new ResizeObserver(() => measure(true));
    observer.current = ro;
    for (const node of nodes.current.values()) ro.observe(node);
    return () => {
      ro.disconnect();
      observer.current = null;
    };
  }, [measure]);
  useLayoutEffect(() => {
    measure(false);
  }, [measure, layout, editing, grid]);
  useLayoutEffect(() => {
    const r = refocus.current;
    if (!r) return;
    refocus.current = null;
    const card = nodes.current.get(r.id);
    const target =
      card?.querySelector<HTMLElement>(
        `[data-layout-control="${r.control}"]:not(:disabled)`,
      ) ?? card?.querySelector<HTMLElement>('.widget-drag-handle');
    if (target && document.activeElement !== target) target.focus();
  });

  useEffect(() => {
    try {
      const { layout, migrated } = loadDashboardLayout(
        localStorage.getItem(dashboardLayoutKey(mobile)),
        localStorage.getItem(legacyDashboardLayoutKey(mobile)),
        mobile,
      );
      setSaved(layout);
      if (migrated) {
        // Carried over once: saved under the new key, so the note shows only this time.
        localStorage.setItem(
          dashboardLayoutKey(mobile),
          serializeDashboardLayout(layout),
        );
        setKept(true);
      }
    } catch {
      setMessage(
        'Layout storage is unavailable. Changes will last for this visit.',
      );
    }
  }, [mobile]);
  function change(next: DashboardLayout) {
    setDraft(next);
  }
  const title = (id: DashboardWidgetId) =>
    dashboardWidgets.find((w) => w.id === id)!.title;
  function move(
    id: DashboardWidgetId,
    direction: DashboardMove,
    control: string,
  ) {
    const next = moveWidget(layout, id, direction, current, grid);
    if (next === layout) return;
    change(next);
    refocus.current = { id, control };
    setMessage(`${title(id)} moved ${direction}.`);
  }
  function finish(save: boolean) {
    if (save && draft) {
      countLayoutSaved(saved, draft);
      setSaved(draft);
      try {
        localStorage.setItem(
          dashboardLayoutKey(mobile),
          serializeDashboardLayout(draft),
        );
        setMessage('Layout saved on this browser.');
      } catch {
        setMessage(
          'Layout applied for this visit. This browser could not save it.',
        );
      }
    } else setMessage('Layout changes canceled.');
    cancelDrag();
    setDraft(null);
    requestAnimationFrame(() => toolbar.current?.focus());
  }
  function cancelDrag() {
    pointer.current = null;
    setDragging(null);
    setPreview(null);
  }
  function dragTo(p: Drag, clientX: number, clientY: number) {
    const el = gridRef.current;
    if (!el) return;
    const rect = el.getBoundingClientRect();
    const column =
      (rect.width - (grid.cols - 1) * grid.gap) / grid.cols + grid.gap;
    p.without ??= placeDashboard(
      { ...p.base, hidden: [...p.base.hidden, p.id] },
      grid,
      heights,
    ).placements;
    const next = dropWidget(
      p.base,
      p.id,
      {
        col: Math.floor((clientX - rect.left) / column) - p.grabCol,
        y: clientY - rect.top - p.grabY,
      },
      p.without,
      grid,
      p.height,
    );
    const value = next === p.base ? null : next;
    p.next = value;
    setPreview((prev) => {
      if (
        prev &&
        value &&
        prev.order.every((id, i) => id === value.order[i]) &&
        dashboardWidgets.every(
          (w) => prev.columns[w.id] === value.columns[w.id],
        )
      )
        return prev;
      return value;
    });
  }
  return (
    <div className={`earnings-layout ${editing ? 'is-editing' : ''}`}>
      {/* No "Your dashboard" header (TRIM-UI): a small ⋯ menu holds Edit layout; the
          toolbar appears only while editing. */}
      {editing ? (
        <div className="earnings-layout-toolbar">
          <div>
            <strong>Editing layout</strong>
            <span>
              Drag a handle or use the arrows. Changes are saved when you
              finish.
            </span>
          </div>
          <div className="earnings-layout-actions">
            <button
              type="button"
              onClick={() => {
                change(defaultDashboardLayout(mobile));
                setMessage('Default layout previewed. Save layout to keep it.');
              }}
            >
              <RotateCcw size={15} /> Reset layout
            </button>
            <button type="button" onClick={() => finish(false)}>
              Cancel
            </button>
            <button
              type="button"
              className="layout-save"
              onClick={() => finish(true)}
            >
              Save layout
            </button>
          </div>
        </div>
      ) : (
        <details className="layout-menu" ref={menu}>
          <summary
            aria-label="Page options"
            title="Page options"
            // Enter and Space open a <summary> natively; the arrow keys reach the items.
          >
            <Ellipsis size={18} aria-hidden="true" />
          </summary>
          <div className="layout-menu-items" role="menu">
            <button
              ref={toolbar}
              type="button"
              role="menuitem"
              onClick={() => {
                menu.current?.removeAttribute('open');
                setDraft(saved);
                setMessage('Editing layout. Move, resize, add or hide cards.');
              }}
            >
              Edit layout
            </button>
            {/* The tour for this screen. */}
            <TourMenuItem
              screen="overview"
              close={() => menu.current?.removeAttribute('open')}
            />
            <span className="layout-menu-note">
              {mobile ? 'Phone' : 'Desktop'} layout · saved on this browser
            </span>
            {/* Test my Mac (beta 55): the nudge key's one test request (Mac only). */}
            <TestMyMac menu />
          </div>
        </details>
      )}
      <p className="layout-announcement" role="status" aria-live="polite">
        {message}
      </p>
      {kept && !editing && (
        <p className="layout-kept">
          {LAYOUT_KEPT_MESSAGE}
          <button
            type="button"
            onClick={() => {
              const lighter = defaultDashboardLayout(mobile);
              setSaved(lighter);
              setKept(false);
              try {
                localStorage.setItem(
                  dashboardLayoutKey(mobile),
                  serializeDashboardLayout(lighter),
                );
              } catch {
                setMessage(
                  'Layout applied for this visit. This browser could not save it.',
                );
              }
            }}
          >
            Use it
          </button>
          <button type="button" onClick={() => setKept(false)}>
            Keep mine
          </button>
        </p>
      )}
      {editing && (
        <div className="layout-available" aria-label="Dashboard cards">
          <span>Show cards</span>
          {dashboardWidgets.map((w) => (
            <label key={w.id}>
              <input
                type="checkbox"
                checked={!layout.hidden.includes(w.id)}
                onChange={(e) =>
                  change({
                    ...layout,
                    hidden: e.target.checked
                      ? layout.hidden.filter((id) => id !== w.id)
                      : [...layout.hidden, w.id],
                  })
                }
              />
              {w.title}
            </label>
          ))}
        </div>
      )}
      {!visible.length && (
        <p className="layout-empty">
          Your dashboard is empty.{' '}
          {editing ? (
            'Select a card above to add it.'
          ) : (
            <button type="button" onClick={() => setDraft(saved)}>
              Edit layout to add cards
            </button>
          )}
        </p>
      )}
      <div
        ref={gridRef}
        className={`earnings-widget-grid ${heights ? 'is-packed' : ''}`}
        style={heights ? { height: packed.height } : undefined}
      >
        {/* DOM order follows the saved stacking order (reading order); a drag preview only
            moves cards, so the dragged handle keeps its pointer capture. */}
        {layout.order.map((id) => {
          const widget = dashboardWidgets.find((w) => w.id === id)!,
            shown = !shownLayout.hidden.includes(id),
            spot = placed.get(id);
          return (
            <div
              key={id}
              ref={nodeRefs[id]}
              data-dashboard-widget={id}
              data-widget-title={widget.title}
              data-width={layout.widths[id]}
              hidden={!shown}
              style={
                heights && shown && spot ? placedStyle(spot, grid) : undefined
              }
              className={`dashboard-widget ${widget.tile ? 'dashboard-tile' : ''} ${dragging === id ? 'is-dragging is-drop-target' : ''} ${!editing && spot && spot.y === 0 && spot.x + spot.span >= grid.cols ? 'is-under-menu' : ''}`}
            >
              {editing && shown && (
                <div className="widget-edit-controls">
                  <button
                    type="button"
                    className="widget-drag-handle"
                    data-layout-control="handle"
                    aria-label={`Drag ${widget.title}`}
                    title="Drag to move. Arrow keys also move this card."
                    onPointerDown={(e) => {
                      if (e.button !== 0) return;
                      const card = nodes.current.get(id),
                        el = gridRef.current;
                      if (!card || !el) return;
                      e.currentTarget.setPointerCapture(e.pointerId);
                      const box = card.getBoundingClientRect(),
                        column =
                          (el.getBoundingClientRect().width -
                            (grid.cols - 1) * grid.gap) /
                            grid.cols +
                          grid.gap;
                      pointer.current = {
                        id,
                        x: e.clientX,
                        y: e.clientY,
                        moved: false,
                        grabCol: Math.max(
                          0,
                          Math.floor((e.clientX - box.left) / column),
                        ),
                        grabY: e.clientY - box.top,
                        base: layout,
                        without: null,
                        height: card.offsetHeight || 1,
                        next: null,
                      };
                    }}
                    onPointerMove={(e) => {
                      const p = pointer.current;
                      if (!p || p.id !== id) return;
                      if (
                        !p.moved &&
                        Math.hypot(e.clientX - p.x, e.clientY - p.y) < 8
                      )
                        return;
                      p.moved = true;
                      setDragging(id);
                      dragTo(p, e.clientX, e.clientY);
                    }}
                    onPointerUp={() => {
                      const p = pointer.current;
                      if (p?.moved && p.next) {
                        change(p.next);
                        refocus.current = { id, control: 'handle' };
                        setMessage(`${widget.title} moved.`);
                      }
                      cancelDrag();
                    }}
                    onPointerCancel={cancelDrag}
                    onKeyDown={(e) => {
                      if (e.key === 'Escape') {
                        cancelDrag();
                        return;
                      }
                      const direction = arrowKeys[e.key];
                      if (!direction) return;
                      e.preventDefault();
                      move(id, direction, 'handle');
                    }}
                  >
                    <GripVertical size={18} />
                  </button>
                  <strong>{widget.title}</strong>
                  <div className="widget-edit-buttons">
                    {(['up', 'down', 'left', 'right'] as const).map(
                      (direction) => {
                        const Icon = moveIcons[direction];
                        const sideways =
                          direction === 'left' || direction === 'right';
                        // Full-width cards have no columns to move between.
                        if (sideways && (spot?.span ?? grid.cols) >= grid.cols)
                          return null;
                        return (
                          <button
                            key={direction}
                            type="button"
                            data-layout-control={direction}
                            aria-label={`Move ${widget.title} ${direction}`}
                            disabled={
                              !!preview ||
                              !canMoveWidget(
                                layout,
                                id,
                                direction,
                                current,
                                grid,
                              )
                            }
                            onClick={() => move(id, direction, direction)}
                          >
                            <Icon size={16} />
                          </button>
                        );
                      },
                    )}
                    {!mobile && (
                      <select
                        aria-label={`${widget.title} width`}
                        value={layout.widths[id]}
                        onChange={(e) =>
                          change(
                            fitWidgetColumn(
                              {
                                ...layout,
                                widths: {
                                  ...layout.widths,
                                  [id]: e.target.value as DashboardWidth,
                                },
                              },
                              id,
                              grid,
                              heights,
                            ),
                          )
                        }
                      >
                        {widget.tile && (
                          <option value="compact">Quarter</option>
                        )}
                        <option value="half">Half</option>
                        <option value="full">Full</option>
                      </select>
                    )}
                    <button
                      type="button"
                      aria-label={`Hide ${widget.title}`}
                      onClick={() => {
                        change({ ...layout, hidden: [...layout.hidden, id] });
                        setMessage(
                          `${widget.title} hidden. Add it again under Show cards.`,
                        );
                      }}
                    >
                      <X size={16} />
                    </button>
                  </div>
                </div>
              )}
              <WidgetBody
                id={id}
                shown={shown}
                embedded={embedded}
                render={render}
              />
            </div>
          );
        })}
      </div>
    </div>
  );
}
