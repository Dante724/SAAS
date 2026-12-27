import { describe, it, expect } from "vitest";
import { readFileSync } from "node:fs";
import { join } from "node:path";

// Settings previews showed "$229.00" (fixed $, .00) and "INVOICE" in capitals, and a greyed
// setting said "Coming soon". Owner rules: shop money format, no .00, no uppercase, plain words.
const dir = join(__dirname);
const files = ["GeneralSettings.tsx", "PublicPagesSettings.tsx", "NotificationsPage.tsx", "FinanceNumbering.tsx", "TeamSettings.tsx"];

describe("Settings preview wording", () => {
  for (const f of files) {
    const src = readFileSync(join(dir, f), "utf8");
    it(`${f}: no hard-coded .00 amounts`, () => {
      expect(src).not.toMatch(/\d\.00\b/);
    });
    it(`${f}: no INVOICE in capitals`, () => {
      expect(src).not.toMatch(/>\s*INVOICE\s*</);
    });
    it(`${f}: no "Coming soon"`, () => {
      expect(src).not.toMatch(/Coming soon/);
    });
  }
});
