// QA Dec 2026 (low #9): the booking summary read "2026-12-21 at 10:00". It reads like a person
// would say it, with the same clock as the time buttons.
import { describe, it, expect } from "vitest";
import { fmtWhen } from "./PublicAppointment";

describe("booking summary date", () => {
  it("is a friendly day, date and time", () => {
    const s = fmtWhen("2026-12-21", "10:00");
    expect(s).toMatch(/^Mon 21 Dec at 10/);
    expect(s).not.toContain("2026-12-21");
  });
});
