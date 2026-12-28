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
    const r = { purchase_price: "" as const, last_cost: 12, has_last_cost: true, chosen: "p1", part_id: "p1" };
    expect(bookedCost(r)).toBe(12);
    expect(costSource(r)).toBe("last_cost");
  });
  it("for a blank cost on a new product (nothing to fall back on), asks for a cost", () => {
    expect(bookedCost({ purchase_price: "", last_cost: null })).toBeNull();
    expect(costSource({ purchase_price: "", last_cost: null, chosen: "__new__" })).toBe("needed");
    // a blank new row even against an unmatched product still needs a cost
    expect(costSource({ purchase_price: "", chosen: "__new__" })).toBe("needed");
  });

  it("follows the chosen candidate's last cost on an 'unsure' row, not the (empty) row level", () => {
    const cands = [{ id: "a", has_last_cost: true, last_cost: 9 }, { id: "b", has_last_cost: false, last_cost: null }];
    // part_id is null on an unsure row; the chosen candidate decides
    const base = { purchase_price: "" as const, part_id: null, candidates: cands };
    expect(costSource({ ...base, chosen: "a" })).toBe("last_cost");
    expect(bookedCost({ ...base, chosen: "a" })).toBe(9);
    // switch to a candidate with no history → a cost is now needed (updates with the choice)
    expect(costSource({ ...base, chosen: "b" })).toBe("needed");
    expect(bookedCost({ ...base, chosen: "b" })).toBeNull();
  });
});

describe("a role that can't see purchase prices (costs redacted from the response)", () => {
  // last_cost / purchase_price are stripped from the preview response for this role; the screen uses
  // the person's typed cost (from the entered row) and the yes/no has_last_cost, never the amount.
  it("a typed cost still posts, even though the amount is shown back as what they typed", () => {
    expect(costSource({ purchase_price: 15, has_last_cost: false, chosen: "p1", part_id: "p1" })).toBe("typed");
    expect(bookedCost({ purchase_price: 15, has_last_cost: false, chosen: "p1", part_id: "p1" })).toBe(15);
  });
  it("a blank row on a product with a last cost posts, showing 'last cost' with no number", () => {
    // has_last_cost survives redaction; last_cost (the amount) does not
    const r = { purchase_price: "" as const, has_last_cost: true, last_cost: undefined, chosen: "p1", part_id: "p1" };
    expect(costSource(r)).toBe("last_cost");
    expect(bookedCost(r)).toBeNull();          // no amount → the review shows "Last cost", not £0
  });
  it("a blank row on a product with no last cost still needs a cost", () => {
    expect(costSource({ purchase_price: "", has_last_cost: false, chosen: "p1", part_id: "p1" })).toBe("needed");
  });
});
