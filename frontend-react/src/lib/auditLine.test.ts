import { describe, it, expect } from "vitest";
import { auditLine } from "./auditLine";

// Time-entry history showed raw values like "confirm needs_review: True → False".
describe("auditLine", () => {
  it("uses the server's plain text when it sends one", () => {
    expect(auditLine({ action: "confirm", field: "needs_review", old: "True", new: "False", text: "Confirmed" })).toBe("Confirmed");
  });
  it("never shows raw keys or True/False without server text", () => {
    const s = auditLine({ action: "edit", field: "needs_review", old: "True", new: "False" });
    expect(s).not.toMatch(/needs_review|True|False/);
    expect(s).toBe("Edit needs review: yes → no");
  });
  it("shows a plain action with no field", () => {
    expect(auditLine({ action: "resolve_dispute" })).toBe("Resolve dispute");
  });
});
