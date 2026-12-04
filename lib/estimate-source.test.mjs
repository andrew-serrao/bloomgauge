import test from "node:test";
import assert from "node:assert/strict";

const {
  stepOf,
  stepInfo,
  tagText,
  stepTitle,
  ladderLines,
  groupShare,
  tagLabel,
  STEPS,
} = await import("./estimate-source.ts");
const { readExpected } = await import("./expected-pay.ts");

const own = { tier: "own", paid: false };
const shared = { tier: "class", paid: true };
const list = { tier: "class", paid: false };
const network = { tier: "network", paid: false };

test("each tier and basis lands on its ladder step, most accurate first", () => {
  assert.deepEqual([own, shared, list, network].map(stepOf), [1, 2, 3, 4]);
  assert.deepEqual(
    STEPS.map((s) => s.bars),
    [4, 3, 2, 1],
  );
  assert.deepEqual([own, shared, list, network].map(tagText), [
    "Your pay",
    "Macs like yours",
    "List price",
    "Rough",
  ]);
  assert.equal(stepTitle(list), "Step 3 of 4: Macs like yours, list price");
});

test("a blended own figure says so only once the group carries 10% or more", () => {
  assert.equal(tagText({ ...own, ownWeight: 0.97 }), "Your pay");
  assert.equal(
    tagText({ ...own, ownWeight: 0.9 }),
    "Your pay + Macs like yours",
  );
  assert.equal(groupShare({ ...own, ownWeight: 0.6 }), 0.4);
  assert.equal(groupShare({ ...shared, ownWeight: 0.6 }), 0);
  const line = ladderLines({ ...own, ownWeight: 0.6 })[0];
  assert.equal(line.state, "using");
  assert.match(line.note, /mixed with Macs like yours \(40%\)/);
});

test("the detail marks the step in use, the better ones missing and the rest below", () => {
  const lines = ladderLines(list);
  assert.deepEqual(
    lines.map((l) => l.state),
    ["missing", "missing", "using", "below"],
  );
  assert.match(lines[0].note, /needs 1 hour serving/);
  assert.match(lines[2].note, /^Using this\./);
  assert.match(tagLabel(network), /step 4 of 4, 4th, very rough/);
  assert.equal(stepInfo(network).step, 4);
});

test("readExpected carries #171 ownWeight for the own tier only", () => {
  const base = {
    usdPerHour: 0.1,
    low: 0.05,
    high: 0.2,
    tier: "own",
    label: "Your recent pay",
  };
  assert.equal(
    readExpected({ ...base, basis: { source: "own", ownWeight: 0.8 } })
      .ownWeight,
    0.8,
  );
  assert.equal(
    readExpected({ ...base, basis: { source: "own" } }).ownWeight,
    null,
  );
  assert.equal(
    readExpected({
      ...base,
      tier: "class",
      basis: { source: "shared", ownWeight: 0.8 },
    }).ownWeight,
    null,
  );
});

test("Control estimates keep the step that priced them, in words where only text fits", async () => {
  const { estimatesRead, estimateSourceText, estimateSource } =
    await import("./mode-confirm.ts");
  const ex = (tier, basis) => ({
    usdPerHour: 0.12,
    low: 0.05,
    high: 0.3,
    tier,
    switchable: true,
    basis,
  });
  const state = estimatesRead([
    { id: "a", expected: ex("own", { source: "own", ownWeight: 0.5 }) },
    { id: "b", expected: ex("class", { source: "shared" }) },
    { id: "c", expected: ex("class", { source: "class" }) },
    {
      id: "d",
      expected: { ...ex("network"), switchable: false },
      incomeNext8h: { usdPerWarmHour: 0.02 },
    },
    { id: "e", observed: { usdPerWarmHour: 0.03, warmHours: 5 } },
    { id: "f" },
  ]);
  assert.equal(
    estimateSourceText(state, "a"),
    "Your pay + Macs like yours ●●●●",
  );
  assert.equal(estimateSourceText(state, "b"), "Macs like yours ●●●○");
  assert.equal(estimateSourceText(state, "c"), "List price ●●○○");
  assert.equal(estimateSourceText(state, "d"), "your forecast");
  assert.equal(estimateSourceText(state, "e"), "your past pay");
  assert.equal(estimateSourceText(state, "f"), "");
  assert.equal(estimateSource(null), null);
});

test('step 2 from 1 or 2 Macs says how many (Oct 30: groups of any size)', () => {
  const one = { tier: 'class', paid: true, macs: 1 };
  assert.equal(tagText(one), '1 Mac like yours');
  assert.equal(tagText({ ...one, macs: 2 }), '2 Macs like yours');
  assert.equal(tagText({ ...one, macs: 3 }), 'Macs like yours');
  assert.equal(tagText({ ...one, macs: null }), 'Macs like yours');
  assert.equal(tagText({ tier: 'class', paid: false, macs: 1 }), 'List price');
  assert.match(ladderLines(one)[1].note, /Only 1 Mac like yours shared real pay on it lately/);
  assert.doesNotMatch(ladderLines({ ...one, macs: 7 })[1].note, /Only/);
});
