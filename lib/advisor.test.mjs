import test from "node:test";
import assert from "node:assert/strict";

const { readAdvice, readCalls, adviceWords, chanceBasis, yesterday, yesterdayTitle, callLine, inTen, dots } =
  await import("./advisor.ts");

const row = (model, usd, extra = {}) => ({ model, usdPerHour: usd, low: usd / 2, high: usd * 2, tier: "own", paid: false, ...extra });
const label = (id) => ({ g: "Gemma 4", q: "Qwen 3.5 9B" })[id] ?? id;

test("a switch reads as one sentence with its lead after cost", () => {
  const a = readAdvice({ kind: "switch", model: row("g", 0.031, { tier: "class", paid: true }), other: row("q", 0.022, { serving: true }), gainUsdPerHour: 0.0075, costUsd: 0.003, chance: 0.54, label: "tossup", basis: "bands", n: 3, held: false });
  assert.equal(adviceWords(a, label).title, "Switch to Gemma 4: about +0.8¢/h");
  assert.equal(inTen(a.chance), "5 in 10");
  assert.equal(dots(a.label), 1);
  assert.match(chanceBasis(a), /3 past calls like this so far/);
});

test("your pick turns the call into advice", () => {
  const a = readAdvice({ kind: "switch", model: row("g", 0.031), other: row("q", 0.022), gainUsdPerHour: 0.0075, costUsd: 0.003, chance: 0.7, label: "likely", basis: "track", n: 24, held: true });
  assert.equal(adviceWords(a, label).title, "Recommended would run Gemma 4: about +0.8¢/h");
  assert.equal(chanceBasis(a), "Of 24 past calls like this on this Mac, about 7 in 10 paid off.");
});

test("stay names the closest model and the switch cost", () => {
  const a = readAdvice({ kind: "stay", model: row("q", 0.022, { serving: true }), other: row("g", 0.023), gainUsdPerHour: 0.0005, costUsd: 0.003, chance: 0.52, label: "tossup", basis: "bands", n: 0, held: false });
  const w = adviceWords(a, label);
  assert.equal(w.title, "Stay on Qwen 3.5 9B");
  assert.equal(w.sub, "Nothing pays enough more to switch. Closest: Gemma 4, 0.1¢/h more, but switching costs 0.3¢.");
  // Oct 30 test build read "Closest: Nemotron 3.5 Lightning, −1.5¢/h, but switching costs 0.4¢".
  const less = readAdvice({ kind: "stay", model: row("q", 0.028, { serving: true }), other: row("g", 0.013), costUsd: 0.004, chance: 0.84, label: "likely" });
  assert.equal(adviceWords(less, label).sub, "Nothing else pays more. Closest: Gemma 4, 1.5¢/h less.");
  const same = readAdvice({ kind: "stay", model: row("q", 0.028, { serving: true }), other: row("g", 0.0281), costUsd: 0.004, chance: 0.5, label: "tossup" });
  assert.equal(adviceWords(same, label).sub, "Nothing else pays more. Closest: Gemma 4, about the same.");
  const alone = readAdvice({ kind: "stay", model: row("q", 0.022), other: null, chance: null, label: null });
  assert.equal(adviceWords(alone, label).sub, "Nothing else can run on this Mac now.");
  assert.equal(readAdvice({ kind: "maybe" }), null);
});

test("yesterday's calls add up graded ones only", () => {
  const now = new Date(2026, 9, 30, 12).getTime() / 1000;
  const y = new Date(2026, 9, 29, 9).getTime() / 1000;
  const calls = readCalls([
    { at: y, kind: "switch", model: "g", other: "q", chance: 0.7, grade: { right: true, netUsd: 0.025, pay: [0.037, 0.0245] } },
    { at: y + 3600, kind: "stay", model: "g", other: "q", chance: 0.6, grade: { right: false, netUsd: -0.011, pay: [0.02, 0.03] } },
    { at: y + 7200, kind: "stay", model: "g", other: "q", chance: 0.6, grade: { none: "q" } },
    { at: now - 60, kind: "stay", model: "g", other: "q", chance: 0.6 },
    { bad: true },
  ]);
  assert.equal(calls.length, 4);
  const s = yesterday(calls, now);
  assert.deepEqual([s.graded, s.right, s.none], [2, 1, 1]);
  assert.equal(yesterdayTitle(s), "Yesterday's calls: 1 of 2 right, net +1.4¢");
  assert.equal(callLine(calls[0], label).result, "Right · +2.5¢");
  assert.equal(callLine(calls[2], label).result, "Can't grade");
  assert.equal(callLine(calls[3], label).result, "Grading after 2 h");
});
