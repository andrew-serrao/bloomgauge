// Real-browser check of the "Your earning days" calendar (Overview card and Earnings detail ›
// Days): at every window width, no cell's text is clipped, wraps, overlaps its neighbour or
// leaves its cell, and every cell in a grid uses the same text sizes. Andrew had to ask for this
// fix in several builds in a row (Oct 23), so run it on every build that touches the calendar,
// the Pulse card or globals.css:
//   pnpm build:local
//   python3 native/collector.py --setup-preview --port 18765 --remote-port 18766 \
//     --data /tmp/cal/history.sqlite3 --static dist/local &
//   node tools/earning-days-layout-check.mjs --url http://127.0.0.1:18765 --out /tmp/cal/shots
// Exits 1 on any failure. The server's own data is never read: /api/earnings-daily is answered
// with synthetic days, the widest amounts included.
import fs from "node:fs";
import path from "node:path";
import assert from "node:assert/strict";
import { pathToFileURL } from "node:url";

const options = Object.fromEntries(
  process.argv
    .slice(2)
    .reduce(
      (out, value, i, args) =>
        i % 2 ? out : [...out, [value.replace(/^--/, ""), args[i + 1]]],
      [],
    ),
);
const base = new URL(options.url ?? "http://127.0.0.1:18765");
assert.equal(base.hostname, "127.0.0.1");
assert(!["8765", "8766"].includes(base.port), "use a throwaway collector port");
const out = options.output ?? options.out ?? null;
if (out) fs.mkdirSync(out, { recursive: true });
const widths = (
  options.widths ??
  "360,390,430,520,600,680,760,900,1000,1100,1180,1280,1440,1800"
)
  .split(",")
  .map(Number);
const themes = (options.themes ?? "dark,light").split(",");
const { chromium } = await import(
  options.playwright
    ? pathToFileURL(options.playwright).href
    : "/opt/node22/lib/node_modules/playwright/index.mjs"
);

const DAY = 86400;
// "narrow" amounts are what a Mac earns now; "wide" adds the biggest a provider could see.
const amounts = {
  narrow: [
    2.52, 2.51, 0.79, 1.4, 2.58, 1.5, 1.59, 2.44, 2.34, 2.18, 1.29, 2.47, 3.81,
    0.89,
  ],
  wide: [
    12.34, 0.05, 105.5, 9.99, 2.52, 48.07, 1.4, 0, 2.44, 999.99, 0.79, 2.18,
  ],
};
function daily(from, to, kind) {
  const first = Math.floor(from / DAY) * DAY;
  const list = amounts[kind];
  const days = [];
  for (let at = first, i = 0; at < to; at += DAY, i++) {
    const usd = list[i % list.length];
    const today = at + DAY > Date.now() / 1000;
    days.push({
      date: new Date(at * 1000).toISOString().slice(0, 10),
      at,
      end: at + DAY,
      from: at,
      to: Math.min(at + DAY, to),
      usd,
      inferenceUsd: usd * 0.8,
      baseUsd: usd * 0.2,
      covered: true,
      status: today ? "today" : i === 0 ? "partial" : "complete",
    });
  }
  const complete = days.filter((d) => d.status === "complete");
  const usd = days.reduce((s, d) => s + d.usd, 0);
  return {
    at: Date.now() / 1000,
    from,
    to,
    timezone: "UTC",
    model: null,
    includesBase: true,
    historyStart: days[0]?.at ?? null,
    days,
    chartTruncated: false,
    models: [],
    usd,
    inferenceUsd: usd * 0.8,
    baseUsd: usd * 0.2,
    completeDays: complete.length,
    averageDayUsd: complete.length
      ? complete.reduce((s, d) => s + d.usd, 0) / complete.length
      : null,
    scope: "account",
  };
}

// Run in the page: one record per calendar, or the list of problems with it.
const measure = () => {
  const problems = [];
  const rect = (n) => n.getBoundingClientRect();
  const calendars = [...document.querySelectorAll(".daily-calendar")].filter(
    (n) => n.getClientRects().length,
  );
  if (!calendars.length)
    return { problems: ["no calendar on the page"], cells: 0 };
  let cells = 0;
  for (const cal of calendars) {
    const sizes = { label: new Set(), month: new Set(), amount: new Set() };
    for (const cell of cal.querySelectorAll(".daily-cell")) {
      cells++;
      const c = rect(cell);
      const what = cell.textContent.replace(/\s+/g, " ").trim();
      const label = cell.querySelector(":scope > span");
      const amount = cell.querySelector(":scope > strong");
      if (!label || !amount) {
        problems.push(`${what}: missing label or amount`);
        continue;
      }
      const lr = rect(label);
      const ar = rect(amount);
      const month = label.querySelector(".daily-month");
      sizes[month ? "month" : "label"].add(getComputedStyle(label).fontSize);
      sizes.amount.add(getComputedStyle(amount).fontSize);
      const line = (n) =>
        parseFloat(getComputedStyle(n).lineHeight) ||
        parseFloat(getComputedStyle(n).fontSize) * 1.2;
      // Amount: one line, whole, inside the cell.
      if (ar.height > line(amount) * 1.5)
        problems.push(
          `${what}: amount wraps (${Math.round(ar.height)} px high)`,
        );
      if (amount.scrollWidth > amount.clientWidth + 1)
        problems.push(`${what}: amount clipped`);
      if (ar.left < c.left - 0.5 || ar.right > c.right + 0.5)
        problems.push(
          `${what}: amount leaves the cell (${Math.round(ar.left - c.left)} to ${Math.round(ar.right - c.right)})`,
        );
      // Label: a plain day number is one line; the first-of-month label is exactly two (month over day).
      const rows = month ? 2 : 1;
      if (lr.height > line(label) * (rows + 0.5))
        problems.push(
          `${what}: day label wraps (${Math.round(lr.height)} px high)`,
        );
      if (label.scrollWidth > label.clientWidth + 1)
        problems.push(`${what}: day label clipped`);
      if (lr.left < c.left - 0.5 || lr.right > c.right + 0.5)
        problems.push(`${what}: day label leaves the cell`);
      // The two never overlap each other (side by side, or stacked).
      const across = Math.min(lr.right, ar.right) - Math.max(lr.left, ar.left);
      const down = Math.min(lr.bottom, ar.bottom) - Math.max(lr.top, ar.top);
      if (across > 0.5 && down > 0.5)
        problems.push(`${what}: day label and amount overlap`);
      // The part-day dot never sits on the text.
      const dot = cell.querySelector(":scope > i");
      if (dot) {
        const dr = rect(dot);
        // The text itself (a block child's box spans the whole cell, its words do not).
        const ink = (n) => {
          const rects = [];
          const walk = document.createTreeWalker(n, NodeFilter.SHOW_TEXT);
          for (let t = walk.nextNode(); t; t = walk.nextNode()) {
            const range = document.createRange();
            range.selectNodeContents(t);
            rects.push(...range.getClientRects());
          }
          return rects;
        };
        for (const [name, list] of [
          ["day label", ink(label)],
          ["amount", ink(amount)],
        ])
          for (const r of list)
            if (
              Math.min(dr.right, r.right) - Math.max(dr.left, r.left) > 0.5 &&
              Math.min(dr.bottom, r.bottom) - Math.max(dr.top, r.top) > 0.5
            )
              problems.push(`${what}: part-day dot covers the ${name}`);
      }
      // Nothing taller than the cell.
      if (
        lr.top < c.top - 0.5 ||
        ar.bottom > c.bottom + 0.5 ||
        lr.bottom > c.bottom + 0.5
      )
        problems.push(`${what}: text taller than the cell`);
    }
    for (const [kind, set] of Object.entries(sizes))
      if (
        Math.max(...[...set].map(parseFloat)) -
          Math.min(...[...set].map(parseFloat)) >
        0.25
      )
        problems.push(
          `${kind} text uses ${[...set].join(" and ")} in one grid`,
        );
  }
  const sizes = calendars.map((cal) => {
    const cell = cal.querySelector(".daily-cell:not(:has(.daily-month))");
    return cell
      ? `${Math.round(rect(cell).width)}px cell, ${getComputedStyle(cell.querySelector("strong")).fontSize} amount, ${getComputedStyle(cell.querySelector("span")).fontSize} day`
      : "?";
  });
  return { problems, cells, sizes };
};

const browser = await chromium.launch({
  executablePath: process.env.CHROMIUM || undefined,
});
const failures = [];
const lines = [];
for (const theme of themes)
  for (const kind of ["narrow", "wide"])
    for (const surface of ["overview", "days"])
      for (const width of widths) {
        const ctx = await browser.newContext({
          viewport: { width, height: 1200 },
          colorScheme: theme,
          timezoneId: "UTC",
          deviceScaleFactor: out ? 2 : 1,
        });
        await ctx.addInitScript((t) => {
          try {
            localStorage.setItem("bloom-theme", t);
            localStorage.setItem("bloom-view-v1", "full");
          } catch {}
        }, theme);
        const page = await ctx.newPage();
        await page.route("**/api/earnings-daily*", (route) => {
          const q = new URL(route.request().url()).searchParams;
          return route.fulfill({
            json: daily(Number(q.get("from")), Number(q.get("to")), kind),
          });
        });
        const errors = [];
        page.on("pageerror", (e) => errors.push(String(e).slice(0, 200)));
        await page.goto(
          `${base.origin}/?screen=${surface === "overview" ? "overview" : "charts"}`,
          { waitUntil: "load" },
        );
        for (let i = 0; i < 4; i++) {
          if (await page.locator(".daily-cell").count()) break;
          await page
            .getByRole("button", { name: "Skip for now", exact: true })
            .click({ timeout: 2500 })
            .catch(() => {});
          await page.waitForTimeout(600);
        }
        if (surface === "days")
          await page
            .getByRole("button", { name: "Days", exact: true })
            .click({ timeout: 4000 })
            .catch(() => {});
        await page
          .waitForSelector(".daily-cell", { timeout: 15000 })
          .catch(() => {});
        await page.waitForTimeout(500);
        const result = await page.evaluate(measure);
        const tag = `${theme} ${kind} ${surface} ${width}px`;
        for (const p of [
          ...result.problems,
          ...errors.map((e) => "page error: " + e),
        ])
          failures.push(`${tag}: ${p}`);
        lines.push(
          `${result.problems.length ? "FAIL" : "ok  "} ${tag}: ${result.cells} cells; ${(result.sizes ?? []).join("; ")}`,
        );
        if (out && theme === themes[0]) {
          const el = page.locator(".daily-earnings-panel:visible").first();
          if (await el.count())
            await el.screenshot({
              path: path.join(out, `${surface}-${kind}-${theme}-${width}.png`),
            });
        }
        await ctx.close();
      }
await browser.close();
console.log(lines.join("\n"));
if (failures.length) {
  const unique = [...new Set(failures)];
  console.log(
    `\n${unique.length} problems, for example:\n` +
      unique.slice(0, 25).join("\n"),
  );
  process.exit(1);
}
console.log(
  "\nEarning days calendar: no clipping, wrapping or overlap at any width.",
);
