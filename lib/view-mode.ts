// Simple or Full (1.63): the same three tabs, with the Simple view showing fewer pages under
// them. A person picks it in the tour's setup step or More › Settings › View, and can switch
// at any time. Nothing is removed in Simple: a hidden page still opens from a link, a
// notification or the tour. The choice stays in this browser (lib/view-mode-store.ts).

export type ViewMode = 'simple' | 'full';
export const VIEW_MODE_KEY = 'bloom-view-v1';

/** Pages the Simple view leaves out of the sub-tab strip. */
export const simpleHiddenScreens: readonly string[] = ['machines', 'rule', 'activity'];

/** The saved choice. Nothing saved (everyone who updates) reads as Full, so only a new person
 * who picks Simple, or skips the tour, sees the short view. */
export function readViewMode(raw: string | null | undefined): ViewMode {
  return raw === 'simple' ? 'simple' : 'full';
}
export const writeViewMode = (mode: ViewMode): string => mode;

/** What each view says it is, in the tour's choice and in Settings. */
export const viewText = {
  title: 'View',
  tourTitle: 'Pick your view',
  simple: 'Simple',
  simpleBody: 'What most people check: are my Macs earning, and the basics.',
  full: 'Full',
  fullBody:
    'Everything, including Manager Switching Rules and the extra Analysis views.',
  change: 'Change it any time in More → Settings → View.',
  settingsBody: 'Simple shows what most people check. Full shows everything.',
  switchToFull: 'Switch to Full',
} as const;

/** The sub-tab pages to list: Full lists all; Simple drops the hidden ones, but never the page
 * on screen (a link can open one). */
export function pagesForMode<T extends readonly [string, string]>(
  pages: readonly T[],
  mode: ViewMode,
  current: string,
): T[] {
  return pages.filter(
    ([id]) =>
      mode === 'full' || id === current || !simpleHiddenScreens.includes(id),
  );
}
