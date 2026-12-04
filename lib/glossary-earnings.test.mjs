// The approved glossary (Andrew, Oct 6) in the Earnings section: Today, Now ¢/h, This hour,
// End of day, Balance, Lifetime, Load + ×usual, Price. The old names stay out of user text.
import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";

const read = (p) => fs.readFileSync(new URL(p, import.meta.url), "utf8");
// Comments may say what a word replaced; only code and text count.
const code = (p) =>
  read(p)
    .replace(/\{\/\*[\s\S]*?\*\/\}/g, "")
    .replace(/\/\*[\s\S]*?\*\//g, "")
    .replace(/(^|\s)\/\/.*$/gm, "$1");

const files = [
  "../components/dashboard/earnings-pulse.tsx",
  "../components/dashboard/hero-meters.tsx",
  "../components/dashboard/hero-pace.tsx",
  "../components/dashboard/hero-balance.tsx",
  "../components/dashboard/pulse-hourly-bars.tsx",
  "../components/dashboard/pulse-day-outlook.tsx",
  "../components/dashboard/daily-earnings.tsx",
  "../components/dashboard/demand-glance.tsx",
  "../components/dashboard/spot-price-chart.tsx",
  "../lib/hero-balance.ts",
  "../lib/day-outlook.ts",
];

test("Earnings: the old names for glossary numbers are gone from user text", () => {
  const banned = [
    /Today so far/,
    /Hour end/,
    /[Hh]our-end estimate/,
    /End-of-hour estimate/,
    /End-of-day estimate/,
    /TODAY’S OUTLOOK|Today’s outlook|Day-end outlook/,
    /Today · end of day/,
    /Available balance/,
    /Lifetime earnings/,
    /Show pace in|Average the pace|pace reading|earnings pace|Building a pace|Pace unavailable/,
    /reference pace|recent pace|steady pace|excluded from pace|rate the pace/,
    /[Ss]pot price/,
    /× usual for this time of day|'Network demand'/,
    /traffic reading|warm traffic|Traffic is work/,
    /level of demand|Busy stretches|demand that holds|live rate/,
    /\bOptimizer\b/,
  ];
  for (const file of files) {
    const text = code(file);
    for (const word of banned)
      assert.doesNotMatch(text, word, `${file} still says ${word}`);
  }
});

test("Earnings: the glossary words are in place", () => {
  const pulse = code("../components/dashboard/earnings-pulse.tsx");
  // 1.62 polish: Today is the glance's tile, and tapping the number is the one ¢ or $ switch
  // (no "Show Now in" setting repeating it).
  assert.doesNotMatch(pulse, /` · Today \$\{money\(today\)\}`/);
  assert.match(
    code("../components/dashboard/home-glance.tsx"),
    /<Total label="Today" /,
  );
  assert.doesNotMatch(pulse, /label="Show Now in"/);
  assert.match(
    pulse,
    /title=\{`Show in \$\{paceUnit === 'cents' \? 'dollars' : 'cents'\} per hour`\}/,
  );
  assert.match(
    code("../components/dashboard/pulse-hourly-bars.tsx"),
    /This hour → ≈\{money\(bars\.current\.projected\)\}/,
  );
  assert.match(
    code("../components/dashboard/pulse-day-outlook.tsx"),
    />End of day<\/span>/,
  );
  // The compact earning-days card (Andrew, Oct 7) has no outlook box; its words follow the
  // glossary too.
  assert.match(
    code("../components/dashboard/daily-earnings.tsx"),
    /'End of day could not be refreshed\. Retrying\.'/,
  );
  const page = code("../app/page.tsx");
  assert.match(page, /label="Balance"/);
  assert.match(page, /label="Lifetime"/);
  assert.match(
    code("../components/dashboard/forecast.tsx"),
    /This hour <span>→ \{time\}<\/span>/,
  );
  // The card's rows and sentence say Load, like the Pulse.
  assert.match(
    code("../components/dashboard/demand-glance.tsx"),
    /`Load \$\{pressureText\(row\.pressure\)\}\$\{row\.trend \? ` \$\{row\.trend\}` : ''\}`/,
  );
  assert.match(
    code("../lib/pay-zones.ts"),
    /`Load \$\{pressureText\(row\.pressure\)\}\$\{limit\}/,
  );
});
