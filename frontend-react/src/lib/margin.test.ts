// One margin rule (owner decision): profit over the sell price, average cost first.
import { describe, it, expect } from "vitest";
import { unitMarginPct } from "./margin";

describe("unitMarginPct", () => {
  it("is profit over the sell price, on the average cost", () => {
    expect(unitMarginPct(100, 60, 80)).toBe(40);
    expect(unitMarginPct(120, 0, 40)).toBe(66.7);      // never bought in: the cost price
    expect(unitMarginPct(50, 60, null)).toBe(-20);     // sells below cost
  });
  it("is not a markup on cost (the catalogue used to show 66.7% for 100 over 60)", () => {
    expect(unitMarginPct(100, 60, 60)).not.toBe(66.7);
  });
  it("has no margin without a sell price", () => {
    expect(unitMarginPct(0, 60, 70)).toBeNull();
    expect(unitMarginPct(null, 60, 70)).toBeNull();
  });
});
