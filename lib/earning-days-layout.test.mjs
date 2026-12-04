// "Your earning days" cell text (Andrew, Oct 23): the day and amount were clipped, overlapped and
// changed size from build to build. These pin the rules that fixed it; the measured check at
// every window width is tools/earning-days-layout-check.mjs (run it when this file, daily-earnings.tsx
// or the calendar CSS changes).
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

const read = (file) =>
  readFileSync(new URL("../" + file, import.meta.url), "utf8");
const css = read("app/globals.css").replace(/\/\*[\s\S]*?\*\//g, "");
const daily = read("components/dashboard/daily-earnings.tsx");

// Every rule block whose selector mentions a daily cell's text.
const blocks = [...css.matchAll(/([^{}]*\.daily-cell[^{}]*)\{([^{}]*)\}/g)].map(
  (m) => ({ selector: m[1].trim(), body: m[2] }),
);

test("the cell sizes its text from its own width", () => {
  const cell = blocks
    .filter((b) => b.selector === ".daily-cell")
    .map((b) => b.body)
    .join("\n");
  assert.match(cell, /container-type:\s*inline-size/);
  assert.match(cell, /flex-wrap:\s*wrap/);
  const amount = blocks.find((b) => b.selector === ".daily-cell > strong");
  assert.match(amount.body, /cqw/);
  assert.match(amount.body, /--earning-days-amount-chars/);
  assert.match(amount.body, /white-space:\s*nowrap/);
  const day = blocks.find((b) => b.selector === ".daily-cell > span");
  assert.match(day.body, /cqw/);
  assert.match(day.body, /white-space:\s*nowrap/);
});

test("no fixed font size on the cell text outside the cell-width rules", () => {
  // A px size on .daily-cell text in a viewport media query or an embedded override is how the
  // size jumped between the Overview card, Earnings detail and the phone.
  for (const b of blocks.filter((b) =>
    /\.daily-cell\s*>\s*(span|strong)/.test(b.selector),
  ))
    for (const m of b.body.matchAll(/font-size:\s*([^;]+);/g))
      assert.match(
        m[1],
        /cqw|clamp\(|^[\d.]+em$/,
        `${b.selector} sets font-size: ${m[1]} (use the cqw rules)`,
      );
  assert.doesNotMatch(
    css,
    /\.is-embedded \.daily-cell\s*>\s*(span|strong)/,
    "the embedded card must not restyle the cell text",
  );
});

test("the part-day dot leaves the amount alone in a narrow cell", () => {
  assert.match(
    css,
    /@container \(max-width: \d+px\) \{[\s\S]*?\.daily-cell > i \{[^}]*bottom:\s*auto/,
  );
});

test("the grid sets one text size for every cell from the longest amount", () => {
  assert.match(daily, /'--earning-days-amount-chars': amountChars/);
  assert.match(
    daily,
    /Math\.max\(5, \.\.\.days\.map\(\(d\) => amountText\(d\)\.length\)\)/,
  );
  // The month label is its own line, not text that wraps by chance.
  assert.match(daily, /className="daily-month"/);
});
