import { describe, it, expect } from "vitest";
import { cash } from "./billing";

describe("money on invoices", () => {
  it("drops .00 on whole amounts, like the rest of the app", () => {
    expect(cash(9400)).not.toMatch(/\.00/);
    expect(cash(9400)).toMatch(/9,400$/);
  });
  it("keeps both digits when there are paise or cents", () => {
    expect(cash(9400.5)).toMatch(/9,400\.50$/);
  });
});
