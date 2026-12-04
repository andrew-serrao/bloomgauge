// The demand bar's key, stripe, gap reasons, usual range and same-chip gray (1.61 A1 to A3, B2):
// what the components and their stylesheet must keep saying. The logic behind them is pinned in
// pay-zones.test.mjs (zoneGaps, same-chip rows) and usual-range.test.mjs.
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';

const read = (p) => fs.readFileSync(new URL(p, import.meta.url), 'utf8');
const css = (p) => read(p).replace(/\/\*[\s\S]*?\*\//g, '');
const bar = read('../components/dashboard/pay-zone-bar.tsx');
const gaps = css('../components/dashboard/pay-zone-gaps.css');
const globals = css('../app/globals.css');
const glance = read('../components/dashboard/demand-glance.tsx');
const hook = read('../components/dashboard/use-hourly-loads.ts');

/** The declarations of the first rule whose selector list contains `selector`. */
const rule = (sheet, selector) => {
  const at = sheet.indexOf(selector);
  assert.ok(at >= 0, `no rule for ${selector}`);
  const open = sheet.indexOf('{', at);
  return sheet.slice(open + 1, sheet.indexOf('}', open));
};

test('the key names every shade the bar draws, Quiet and the stripe included', () => {
  assert.match(bar, /\(\['quiet', 'fair', 'good', 'great'\] as const\)\.map/);
  assert.match(bar, /data-zone="nodata" \/> not enough data/);
  assert.match(bar, /data-zone="chip" \/> \{CHIP_LABEL\}/);
  assert.match(bar, /<b className="pay-zone-range" \/> usual range this week/);
  // Quiet's swatch has an outline, so a dark or a light card shows it.
  assert.match(
    rule(gaps, ".pay-zone-key .pay-zone-swatch[data-zone='quiet']"),
    /box-shadow/,
  );
});

test('the stripe is lines in an outlined box, not the empty track gray, and has one home', () => {
  const stripe = rule(
    gaps,
    ".pay-zone-bar .pay-zone-segment[data-zone='nodata'],",
  );
  assert.match(stripe, /repeating-linear-gradient/);
  assert.match(stripe, /transparent/);
  assert.doesNotMatch(stripe, /var\(--c-1c2430\)|var\(--muted\)|var\(--card\)/);
  assert.match(
    rule(gaps, ".pay-zone-bar .pay-zone-segment[data-zone='nodata'] {"),
    /box-shadow/,
  );
  // The old flat hatch of the empty track is gone from the main stylesheet.
  assert.doesNotMatch(globals, /nodata|data-kind='none'/);
  // …while Quiet keeps the shade the Pulse ruler matches (pulse-ruler.test.mjs).
  assert.match(
    rule(globals, ".pay-zone-segment[data-zone='quiet']"),
    /background: var\(--c-1c2430\)/,
  );
});

test('a gap is a button: a tap, Enter or focus shows its reason; Escape or a tap elsewhere hides it', () => {
  assert.match(
    bar,
    /<button\s+key=\{`\$\{g\.from\}-\$\{g\.why\}`\}\s+type="button"/,
  );
  assert.match(bar, /aria-label=\{g\.text\}/);
  assert.match(bar, /onClick=\{/);
  assert.match(bar, /onFocus=\{/);
  assert.match(bar, /matches\(':focus-visible'\)/);
  assert.match(bar, /onBlur=\{/);
  assert.match(bar, /event\.key === 'Escape'/);
  assert.match(bar, /addEventListener\('pointerdown'/);
  // The reason shows once on screen; the button's own name is what a screen reader reads.
  assert.match(bar, /className="pay-zone-gap-reason"\s+aria-hidden="true"/);
  // Buttons inside role="img" are not exposed: a bar with gaps is a group.
  assert.match(bar, /role=\{gaps\.length \? 'group' : 'img'\}/);
  // A finger reaches a 12px bar: 10px more above and below.
  assert.match(rule(gaps, '.pay-zone-gap::before'), /inset: -10px 0/);
  assert.match(gaps, /\.pay-zone-bar \.pay-zone-gap:focus-visible/);
});

test('the usual range shows only where the week’s series is: no range, no bracket, no text', () => {
  assert.match(bar, /\{range && \(\s*<b\s+className="pay-zone-range"/);
  assert.match(bar, /\{range && \(\s*<li>\s*<b className="pay-zone-range" \/>/);
  assert.match(
    glance,
    /usualRange\(hourly, model, hour, reading\?\.load \?\? null\)/,
  );
  assert.match(glance, /range: range && \{ lo: range\.lo, hi: range\.hi \}/);
  assert.match(glance, /detail && busier \? `\$\{detail\}, \$\{busier\}` : detail/);
  assert.match(glance, /range=\{rows\.some\(\(r\) => r\.range\)\}/);
});

test('the hourly series is a hint: a failed read keeps the last one and says nothing', () => {
  assert.doesNotMatch(hook, /startChartPolling|support-issue|reportIssue/);
  assert.match(hook, /sharedGet\(\s*'\/api\/network\/view'/);
  assert.match(hook, /catch \{\s*delay = RETRY_MS;/);
});

test('a same-chip row is gray all through and says so in words', () => {
  assert.match(bar, /data-source=\{zones\.source\}/);
  for (const zone of ['quiet', 'fair', 'good', 'great'])
    assert.match(
      gaps,
      new RegExp(
        `\\.pay-zone-bar\\[data-source='chip'\\] \\.pay-zone-segment\\[data-zone='${zone}'\\]`,
      ),
    );
  assert.match(
    glance,
    /row\.zones\.source === 'chip' && <small>\{CHIP_LABEL\}<\/small>/,
  );
  assert.match(
    glance,
    /chip=\{rows\.some\(\(r\) => r\.zones\.source === 'chip'\)\}/,
  );
});

test('the new styles use the theme’s tokens only and do not move', () => {
  assert.doesNotMatch(
    gaps,
    /#[0-9a-fA-F]{3,8}\b|\brgba?\(|\bhsla?\(|\b(?:white|black|red|green|blue|gray|grey)\b/,
  );
  // Nothing animates, so prefers-reduced-motion has nothing to switch off.
  assert.doesNotMatch(gaps, /transition|animation|@keyframes/);
});

test('both places the bar appears share it: the card and Manager’s rule', () => {
  for (const file of [
    'switch-rules.tsx',
    'switch-rules-row.tsx',
    'demand-glance.tsx',
  ])
    assert.match(
      read(`../components/dashboard/${file}`),
      /from '\.\/pay-zone-bar'/,
    );
  // Switch rules draws Quiet a shade apart from its card: its key swatch does too.
  assert.match(
    rule(
      gaps,
      ".switch-rules .pay-zone-key .pay-zone-swatch[data-zone='quiet']",
    ),
    /var\(--c-222a3a\)/,
  );
});
