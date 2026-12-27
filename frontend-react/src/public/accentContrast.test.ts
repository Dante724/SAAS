// The customer's pages paint buttons and chips in the shop's own colour. A shop can pick a light
// colour (yellow, mint), so text on it must come from onColor(), never a fixed white.
import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import { onColor } from "./PublicLayout";

describe("text on the shop's colour", () => {
  it("is dark on a light shop colour and white on a dark one", () => {
    expect(onColor("#ffd60a")).toBe("#111827");
    expect(onColor("#0b3d91")).toBe("#ffffff");
  });

  it("is never a fixed white on the customer pages", () => {
    const hits: string[] = [];
    for (const f of readdirSync(__dirname).filter((n) => n.endsWith(".tsx") && !n.includes(".test."))) {
      readFileSync(join(__dirname, f), "utf8").split("\n").forEach((line, i) => {
        const onAccent = /background:\s*accent\b/.test(line);
        if (onAccent && (/color:\s*"#fff(?:fff)?"/i.test(line) || /\btext-white\b/.test(line))) hits.push(`${f}:${i + 1}`);
      });
    }
    expect(hits).toEqual([]);
  });
});
