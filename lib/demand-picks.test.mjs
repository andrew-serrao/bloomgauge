import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { defaultDemandPicks } from "./demand-picks.ts";

const ranked = ["a", "b", "c", "d", "e"];

test("Demand over time opens on the hosted model, then the top models fill to three", () => {
  assert.deepEqual(defaultDemandPicks(ranked, ["d"]), ["d", "a", "b"]);
  assert.deepEqual(defaultDemandPicks(ranked, ["a"]), ["a", "b", "c"]);
  assert.deepEqual(defaultDemandPicks(ranked, ["e", "c"]), ["e", "c", "a"]);
});

test("Nothing hosted, or hosted with no history: the top three as before", () => {
  assert.deepEqual(defaultDemandPicks(ranked, []), ["a", "b", "c"]);
  assert.deepEqual(defaultDemandPicks(ranked, ["zz"]), ["a", "b", "c"]);
  assert.deepEqual(defaultDemandPicks([], ["a"]), []);
});

test("Three or more hosted: all of them (up to six), no fill", () => {
  assert.deepEqual(defaultDemandPicks(ranked, ["e", "d", "c", "b"]), [
    "e",
    "d",
    "c",
    "b",
  ]);
});

test("The panel freezes the default once hosting is known, so later ranking moves never swap lines", () => {
  const src = readFileSync(
    new URL("../components/dashboard/model-demand.tsx", import.meta.url),
    "utf8",
  );
  assert.match(src, /defaultDemandPicks\(/);
  assert.match(src, /hosting !== null/);
  const tab = readFileSync(
    new URL("../components/dashboard/optimizer-tab.tsx", import.meta.url),
    "utf8",
  );
  assert.match(tab, /hosting=\{pay\.hosting\}/);
});
