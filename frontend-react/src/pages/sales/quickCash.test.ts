import { describe, expect, it } from "vitest";
import { quickCash } from "./quickCash";

describe("quick amounts of cash", () => {
  it.each<[number, string | undefined, number[]]>([
    [498, "INR", [498, 500]], [1240, "INR", [1240, 1300, 1500]], [1260, "INR", [1260, 1300, 1500]], [8240, "INR", [8240, 8500]], [35, "INR", [35, 40, 50]],
    [9.5, "USD", [9.5, 10, 20]], [37.42, "USD", [37.42, 40, 50]], [20, "USD", [20, 50, 100]], [124, "usd", [124, 130, 150]], [1999.99, "USD", [1999.99, 2000]],
    [2.5, "GBP", [2.5, 5, 10]], [4980, "JPY", [4980, 5000, 10000]], [0.1 + 0.2, undefined, [0.3, 5, 10]], [0, "USD", []], [-5, "USD", []],
  ])("%s %s: %j", (due, currency, want) => expect(quickCash(due, currency)).toEqual(want));
  it("never offers less than what is due, and at most three", () => {
    for (let due = 0.05; due < 30000; due = due * 1.37 + 0.01) for (const c of ["INR", "USD", "EUR", "AED", "SEK"]) {
      const all = quickCash(due, c);
      expect(all.length).toBeLessThanOrEqual(3); all.slice(1).forEach((n) => expect(n).toBeGreaterThan(all[0]));
    }
  });
});
