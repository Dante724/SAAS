// Blocker B-01 follow-up: the New stock posting screen must keep a blank cost apart from a typed 0.
// A blank row ("" — nobody typed a cost) is sent as null so the server falls back to the product's
// last known cost (or refuses a brand-new product); a typed 0 is sent as 0 (free stock on purpose).
// Earlier the screen sent `Number(x) || null`, which turned a deliberate 0 into a blank and silently
// booked free stock, and never showed that a blank row would be booked at the last cost.
import { describe, it, expect } from "vitest";

import { postingCost, bookedCost, costSource } from "./pasteMap";

describe("posting cost sent to the server", () => {
  it("a blank cost is sent as null (server uses the last known cost, or refuses)", () => {
    expect(postingCost("")).toBeNull();
    expect(postingCost(null)).toBeNull();
    expect(postingCost(undefined)).toBeNull();
  });
  it("a typed 0 is sent as 0 — free stock on purpose, never collapsed to blank", () => {
    expect(postingCost(0)).toBe(0);
  });
  it("a real cost is sent as that number", () => {
    expect(postingCost(40)).toBe(40);
    expect(postingCost(12.5)).toBe(12.5);
  });
});

describe("the cost the review shows will be booked", () => {
  it("shows the typed cost when one was entered (including 0)", () => {
    expect(bookedCost({ purchase_price: 40, last_cost: 12 })).toBe(40);
    expect(costSource({ purchase_price: 40, last_cost: 12, chosen: "p1", part_id: "p1" })).toBe("typed");
    expect(bookedCost({ purchase_price: 0, last_cost: 12 })).toBe(0);
    expect(costSource({ purchase_price: 0, last_cost: 12, chosen: "p1", part_id: "p1" })).toBe("typed");
  });
  it("for a blank cost on an existing product, shows the last known cost and flags it", () => {
    expect(bookedCost({ purchase_price: "", last_cost: 12 })).toBe(12);
    expect(costSource({ purchase_price: "", last_cost: 12, chosen: "p1", part_id: "p1" })).toBe("last_cost");
  });
  it("for a blank cost on a new product (nothing to fall back on), asks for a cost", () => {
    expect(bookedCost({ purchase_price: "", last_cost: null })).toBeNull();
    expect(costSource({ purchase_price: "", last_cost: null, chosen: "__new__" })).toBe("needed");
    // a blank new row even against an unmatched product still needs a cost
    expect(costSource({ purchase_price: "", chosen: "__new__" })).toBe("needed");
  });
});
