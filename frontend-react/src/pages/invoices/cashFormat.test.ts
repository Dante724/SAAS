import { describe, it, expect } from "vitest";
import { cash, daysLate } from "./billing";

describe("money on invoices", () => {
  it("drops .00 on whole amounts, like the rest of the app", () => {
    expect(cash(9400)).not.toMatch(/\.00/);
    expect(cash(9400)).toMatch(/9,400$/);
  });
  it("keeps both digits when there are paise or cents", () => {
    expect(cash(9400.5)).toMatch(/9,400\.50$/);
  });
});

describe("days late", () => {
  const old = { due_at: "2020-01-01", balance_due: 50, status: "sent" };
  it("is the server's count when it sends one (the branch's calendar), even when this browser's date would say otherwise", () => {
    expect(daysLate({ ...old, days_late: 0 })).toBe(0);       // a dropped job, or not yet due in the branch
    expect(daysLate({ ...old, days_late: 3 })).toBe(3);
  });
  it("is worked out here only when the server sends none", () => {
    expect(daysLate(old)).toBeGreaterThan(1000);
  });
});

