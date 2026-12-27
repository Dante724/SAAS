// Every label in the team member and commission rule panels must point at its field (htmlFor = id),
// so clicking the label focuses the field and screen readers read the name (deep anti-slop audit).
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";

describe("Settings panel labels", () => {
  it("are tied to their fields", () => {
    const src = readFileSync(join(__dirname, "SettingsHub.tsx"), "utf8").split("\n");
    const loose = src.flatMap((l, i) => (/<label className=\{lblc\}>/.test(l) ? [`SettingsHub.tsx:${i + 1}`] : []));
    expect(loose).toEqual([]);
  });
});
