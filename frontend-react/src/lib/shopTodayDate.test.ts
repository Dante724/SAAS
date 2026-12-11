// A shop ahead of this computer's clock picks its own day: at 13:55 New York time on Dec 11 it is
// already Dec 12 in India, and the date pickers and presets must say Dec 12.
import { describe, it, expect } from "vitest";
import { shopTodayDate } from "./shopTime";

describe("shopTodayDate", () => {
  const now = new Date("2026-12-11T18:55:00Z");   // 13:55 in New York, 00:25 on Dec 12 in India
  it("is the shop's day, not the computer's", () => {
    const d = shopTodayDate("Asia/Kolkata", now);
    expect([d.getFullYear(), d.getMonth() + 1, d.getDate()]).toEqual([2026, 12, 12]);
    const ny = shopTodayDate("America/New_York", now);
    expect([ny.getFullYear(), ny.getMonth() + 1, ny.getDate()]).toEqual([2026, 12, 11]);
  });
  it("is a local midnight, so date arithmetic for presets works", () => {
    const d = shopTodayDate("Asia/Kolkata", now);
    expect([d.getHours(), d.getMinutes()]).toEqual([0, 0]);
  });
});

import { money } from "../pages/orders/types";
describe("money", () => {
  it("shows both decimal digits when there are any, none for whole amounts", () => {
    expect(money(129959.5, "₹")).toBe("₹129,959.50");
    expect(money(18000, "₹")).toBe("₹18,000");
    expect(money(40.05, "$")).toBe("$40.05");
    expect(money(-135, "₹")).toBe("−₹135");
    expect(money(12, "$", true)).toBe("$12.00");
  });
});
