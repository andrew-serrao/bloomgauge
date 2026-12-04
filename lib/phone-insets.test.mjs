// Andrew's iPhone, Oct 7 (Home Screen web app, 393×852, status bar 59 px, home indicator
// 34 px): the day sheet's × sat under the clock and battery, and the whole app ended about a
// centimetre above the bottom of the screen. Also the Pulse's fixed tops (Andrew, Oct 7:
// "no need to stretch out dynamically on the pulse meter").
import assert from 'node:assert/strict';
import fs from 'node:fs';
import { registerHooks } from 'node:module';
import test from 'node:test';
import { fileURLToPath, pathToFileURL } from 'node:url';

const root = new URL('../', import.meta.url);
registerHooks({
  resolve(specifier, context, next) {
    const parent = context.parentURL ?? '';
    if (
      (specifier.startsWith('./') || specifier.startsWith('../')) &&
      parent.startsWith(root.href) &&
      !parent.includes('/node_modules/')
    ) {
      const base = fileURLToPath(new URL(specifier, parent));
      for (const file of [base, base + '.ts'])
        if (fs.existsSync(file) && fs.statSync(file).isFile())
          return { url: pathToFileURL(file).href, shortCircuit: true };
    }
    return next(specifier, context);
  },
});

const read = (file) => fs.readFileSync(new URL(file, import.meta.url), 'utf8');
/** The bodies of every block that opens with `opening` (brace-matched). */
const mediaBlocks = (css, opening) => {
  const blocks = [];
  for (let at = css.indexOf(opening); at >= 0; at = css.indexOf(opening, at + 1)) {
    let depth = 0;
    for (let i = at + opening.length - 1; i < css.length; i++) {
      if (css[i] === '{') depth++;
      else if (css[i] === '}' && --depth === 0) {
        blocks.push(css.slice(at + opening.length, i));
        break;
      }
    }
  }
  return blocks;
};
const { standaloneShortfall } = await import('./mobile-viewport.ts');
const { pulseRuler, rulerDial, normalLine } = await import('./pulse-ruler.ts');
const { paceTop, paceOver, paceScale } = await import('./hero-pace.ts');

// The screenshot's numbers: the tab bar ended at 793 px on an 852 px screen.
const iphone = {
  height: 793,
  innerHeight: 793,
  innerWidth: 393,
  screenWidth: 393,
  screenHeight: 852,
  safeTop: 59,
  standalone: true,
};

test('the Home Screen app’s viewport short by the status bar reads 59 px more; every other case reads 0', () => {
  assert.equal(standaloneShortfall(iphone), 59);
  // WebKit fixed: the viewport is the screen.
  assert.equal(standaloneShortfall({ ...iphone, height: 852, innerHeight: 852 }), 0);
  // A Safari tab (its toolbars take the rest), never standalone.
  assert.equal(standaloneShortfall({ ...iphone, standalone: false }), 0);
  // The keyboard is up: the visual viewport shrinks, keep reading it as it is.
  assert.equal(standaloneShortfall({ ...iphone, height: 470 }), 0);
  // A shortfall that isn't the status bar (an iPad window, Split View): left alone.
  assert.equal(standaloneShortfall({ ...iphone, innerHeight: 700, height: 700 }), 0);
  // No status bar inset (landscape iPhone): nothing to add.
  assert.equal(
    standaloneShortfall({ ...iphone, innerWidth: 852, innerHeight: 393, height: 393, safeTop: 0 }),
    0,
  );
  // Landscape with an inset and a short viewport: measured against the short screen side.
  assert.equal(
    standaloneShortfall({ ...iphone, innerWidth: 852, innerHeight: 373, height: 373, safeTop: 20 }),
    20,
  );
  // Within 2 px of the inset (rounding), and unreadable values.
  assert.equal(standaloneShortfall({ ...iphone, safeTop: 58 }), 59);
  assert.equal(standaloneShortfall({ ...iphone, safeTop: 47 }), 0);
  assert.equal(standaloneShortfall({ ...iphone, screenHeight: NaN }), 0);
});

test('the readings go on <html>, so the dialogs portaled outside the frame size to them too', () => {
  const lib = read('./mobile-viewport.ts');
  assert.match(lib, /const root = document\.documentElement;/);
  // WebKit paints nothing below the short viewport (Oct 7 18:52: labels cut off), so the frame
  // is never sized past it.
  assert.match(lib, /root\.style\.setProperty\('--app-viewport-height', `\$\{height\}px`\);/);
  assert.doesNotMatch(lib, /height \+ extra/);
  assert.match(lib, /root\.style\.setProperty\('--app-viewport-extra', `\$\{extra\}px`\);/);
  assert.match(lib, /padding-top:env\(safe-area-inset-top,0px\)/);
  const css = read('../app/globals.css');
  // The frame (and so the tab bar, its last grid row) fills that height from the top.
  assert.match(
    css,
    /\.app-mobile-frame \{\s+position: fixed;\s+top: var\(--app-viewport-top, 0px\);[\s\S]*?height: var\(--app-viewport-height, 100dvh\);\s+display: grid;\s+grid-template-rows: minmax\(0, 1fr\) auto;/,
  );
});

test('the tab bar reaches the bottom edge: the home indicator is padding inside it, once', () => {
  const css = read('../app/globals.css');
  const nav = css.match(/\.app-bottom-nav \{[^}]*\}/g).find((rule) => rule.includes('grid-template-columns'));
  assert.match(
    nav,
    /padding: 4px max\(8px, env\(safe-area-inset-left\)\)\s+max\(8px, env\(safe-area-inset-bottom\) - var\(--app-viewport-extra, 0px\)\)\s+max\(8px, env\(safe-area-inset-right\)\);/,
  );
  assert.doesNotMatch(nav, /margin-bottom|bottom:/);
  // The page above it doesn't add the inset again: the phone page pads 16px, and its own
  // ≤480px rule (top and bottom insets) is replaced for the app layout.
  assert.match(
    css,
    /\.dashboard\.mobile-app \{[^}]*padding-top: 0;\s+padding-bottom: 16px;/,
  );
});

test('every phone dialog sits inside the safe area, centred between the status bar and the home indicator', () => {
  const css = read('../app/globals.css');
  const phone = css.slice(css.indexOf('Phone dialogs stay inside the safe area'));
  assert.match(
    phone,
    /--dialog-safe-top: calc\(\s*var\(--app-viewport-top, 0px\) \+ env\(safe-area-inset-top, 0px\) \+ 12px\s*\);/,
  );
  assert.match(
    phone,
    /--dialog-safe-height: calc\(\s*var\(--app-viewport-height, 100dvh\) - env\(safe-area-inset-top, 0px\) -\s+max\(0px, env\(safe-area-inset-bottom, 0px\) - var\(--app-viewport-extra, 0px\)\) -\s+24px\s*\);/,
  );
  assert.match(
    phone,
    /\[data-slot='dialog-content'\] \{\s+top: calc\(var\(--dialog-safe-top\) \+ var\(--dialog-safe-height\) \/ 2\);\s+max-height: var\(--dialog-safe-height\);/,
  );
  // The dim layer covers the whole visible screen, not just the short viewport.
  assert.match(
    phone,
    /\[data-slot='dialog-overlay'\] \{\s+top: var\(--app-viewport-top, 0px\);\s+bottom: auto;\s+height: var\(--app-viewport-height, 100dvh\);/,
  );
  // The × is a 44px target in the corner (lucide's 28px button before).
  assert.match(
    phone,
    /\[data-slot='dialog-content'\] > \.dialog-x \{\s+top: 4px;\s+right: 4px;\s+width: 44px;\s+height: 44px;/,
  );
  assert.match(read('../components/ui/dialog.tsx'), /className="dialog-x absolute top-2 right-2"/);
  // Each dialog's own phone height is the safe one (Sep 30's fix was overridden by a
  // 100dvh - 28px phone rule; that rule is gone everywhere).
  const phoneBlocks = mediaBlocks(css, '@media (max-width: 680px) {').join('\n');
  for (const name of [
    'support-report-dialog',
    'range-dialog',
    'day-detail-dialog',
  ]) {
    const rules = [
      ...phoneBlocks.matchAll(
        new RegExp(`\\.${name}\\[data-slot='dialog-content'\\] \\{([^}]*)\\}`, 'g'),
      ),
    ];
    assert.ok(rules.length, name);
    for (const [, body] of rules)
      assert.match(body, /max-height: var\(--dialog-safe-height\);/, name);
  }
  // …and it wins on a phone: the last rule for each dialog that applies at phone width (not a
  // min-width-only block) is the safe height (nightly check Oct 8: the range dialog's phone rule
  // came before an unconditional one with the same selector, so 100dvh won).
  const rulesInOrder = (name) => {
    const out = [];
    const re = new RegExp(`\\.${name}\\[data-slot='dialog-content'\\] \\{([^}]*)\\}`, 'g');
    for (const m of css.matchAll(re)) {
      // The innermost @media around this rule, if any.
      const before = css.slice(0, m.index);
      let depth = 0;
      let media = null;
      for (let i = before.length - 1; i >= 0; i--) {
        if (before[i] === '}') depth++;
        else if (before[i] === '{') {
          if (depth === 0) {
            const head = before.slice(before.lastIndexOf('\n', i) + 1, i).trim();
            if (head.startsWith('@media')) media = head;
            break;
          }
          depth--;
        }
      }
      out.push({ media, body: m[1] });
    }
    return out;
  };
  for (const name of [
    'support-report-dialog',
    'range-dialog',
    'day-detail-dialog',
  ]) {
    const onPhone = rulesInOrder(name).filter(
      (r) => /max-height/.test(r.body) && !/min-width/.test(r.media ?? ''),
    );
    assert.ok(onPhone.length, name);
    const last = onPhone[onPhone.length - 1];
    assert.match(last.media ?? '', /max-width: 680px/, name);
    assert.match(last.body, /max-height: var\(--dialog-safe-height\);/, name);
  }
  // Desktop keeps the range dialog's own height.
  assert.match(
    css,
    /\.range-dialog\[data-slot='dialog-content'\] \{\s+width: 360px;\s+max-width: calc\(100vw - 32px\);\s+max-height: calc\(\s*100dvh - 32px - env\(safe-area-inset-top\) - env\(safe-area-inset-bottom\)\s*\);/,
  );
  assert.doesNotMatch(css, /max-height: calc\(100dvh - 28px\)/);
  assert.doesNotMatch(css, /max-height: 90dvh/);
  // Bottom-anchored phone strips leave out the safe area the unpainted strip covers (--app-viewport-extra).
  assert.match(
    css,
    /bottom: calc\(\s*90px \+ max\(0px, env\(safe-area-inset-bottom\) - var\(--app-viewport-extra, 0px\)\)\s*\);/,
  );
  assert.match(
    css,
    /bottom: calc\(\s*max\(0px, env\(safe-area-inset-bottom, 0px\) - var\(--app-viewport-extra, 0px\)\) \+ 76px\s*\);/,
  );
});

// Beta 57 replaced beta 56's fixed 0–4× dial (× this model's time-adjusted reference) and the
// graph's 4×-that-reference top: Andrew (Oct 7 ~17:45) wants ONE money scale for the whole Mac.
// His Mac's ruler on Oct 7 (native/collector.py mac_reference, read-only on his database).
const andrew = (normal) => ({
  hours: 168,
  models: 6,
  p50: 0.0665,
  p75: 0.1146,
  p90: 0.1516,
  p99Hour: 0.1992,
  avg: 0.0776,
  p99Minute: 0.2522,
  normal,
  gemma: null,
  cell: 'M5 Pro|48',
});

test('the ¢/h meter has one fixed money scale: the same needle and word at 1 PM and 2 AM (Andrew, Oct 7)', () => {
  // "If I see Gemma at 20 cent per hour at 1pm and it says supercharged and the pointer is
  // towards the right end of the meter, I should see that exact same readout at 2am."
  const onePm = andrew({ hour: 13, ratePerHour: 0.078, hours: 30, days: 13 });
  const twoAm = andrew({ hour: 2, ratePerHour: 0.062, hours: 25, days: 12 });
  const a = rulerDial(0.2, pulseRuler(onePm));
  const b = rulerDial(0.2, pulseRuler(twoAm));
  assert.deepEqual(a, b);
  assert.equal(a.top, 0.3);
  assert.ok(Math.abs(a.fraction - 0.2 / 0.3) < 1e-12);
  assert.equal(a.label, 'On fire');
  // Time of day is the line underneath, and only there.
  assert.equal(normalLine(0.2, onePm), '2.6× normal for 1 PM (all days)');
  assert.equal(normalLine(0.2, twoAm), '3.2× normal for 2 AM (all days)');
  // Above the top: pinned at the end with the ▲ (`over`); the number stays exact elsewhere.
  const over = rulerDial(4.39, pulseRuler(onePm));
  assert.equal(over.fraction, 1);
  assert.equal(over.over, true);
  assert.equal(rulerDial(0.3, pulseRuler(onePm)).over, false);
  assert.equal(rulerDial(null, pulseRuler(onePm)).fraction, 0);
  assert.equal(rulerDial(null, pulseRuler(onePm)).label, null);
  const component = read('../components/dashboard/earnings-pulse.tsx');
  assert.match(
    component,
    /const dial = rulerDial\(rate, \{ \.\.\.ruler, top: paceLine\.scale \}, settled\);/,
  );
  assert.doesNotMatch(component, /pinnedPulseDial|pulseDial\(|pulseComparisonLabel/);
  assert.match(component, /\{dial\.over && \(/);
  // ¢ ticks, not ×: the meter's middle and end in the Now unit.
  assert.match(component, /\{paceTick\(paceLine\.scale \/ 2\)\}/);
  assert.match(component, /\{paceTick\(paceLine\.scale\)\}/);
});

test('the hour graph’s ¢ axis is the same ruler top at any hour, on any model; ▲ above it', () => {
  // Wed 5 PM, Oct 7: beta 56 drew the line to 4 × 3.09¢ → 15¢ and it ran off the top 64% of
  // the hour. The ruler's top is 30¢ whatever the hour, the model or the window.
  const top = pulseRuler(andrew(null)).top;
  assert.equal(top, 0.3);
  const points = [
    { at: 100, rate: 0.14 },
    { at: 160, rate: 0.62 }, // one finished request's lump
    { at: 220, rate: 0.12 },
    { at: 280, rate: 4.39 },
  ];
  assert.equal(paceTop(top, points, 0.1, 1000), 0.3);
  assert.equal(paceTop(top, [], null, 1000), 0.3);
  // No ruler yet: the hour's peak, as before.
  assert.equal(paceTop(null, points, 0.1, 1000), paceScale(points, 0.1, 1000));
  // Each run above the top is one small ▲ at its peak.
  assert.deepEqual(
    paceOver(points, 1000, 0.3).map((r) => r.peak),
    [0.62, 4.39],
  );
  const hook = read('../components/dashboard/hero-pace.tsx');
  assert.match(hook, /const scale = paceTop\(rulerTop, points, rate, end\);/);
  assert.match(hook, /const clipped = rulerTop != null \? paceOver\(points, end, scale\) : \[\];/);
});
