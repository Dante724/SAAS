// Blocker B-01 follow-up: the New stock posting screen must keep a blank cost apart from a typed 0.
// A blank row ("" — nobody typed a cost) is sent as null so the server falls back to the product's
// last known cost (or refuses a brand-new product); a typed 0 is sent as 0 (free stock on purpose).
// Earlier the screen sent `Number(x) || null`, which turned a deliberate 0 into a blank and silently
// booked free stock, and never showed that a blank row would be booked at the last cost.
import { describe, it, expect } from "vitest";

import { postingCost, bookedCost, costSource, initialChoice, needsChoice, isNewChoice, knownCost } from "./pasteMap";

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

// B6: picking a product on a purchase-order line prefills a real cost only when there is one; a
// never-priced product (0 or unset), or a cost hidden from the role (undefined), leaves the line
// BLANK ("") so it is never saved — and received — at a silent 0. Earlier the drawers did
// `(p.cost_price ?? p.avg_cost) || 0`, which forced 0 onto all three cases.
describe("prefilling a PO line's cost when a product is chosen", () => {
  it("prefills the catalogue cost when the product has one", () => {
    expect(knownCost({ cost_price: 45 })).toBe(45);
  });
  it("falls back to the moving-average when there is no catalogue cost", () => {
    expect(knownCost({ cost_price: 0, avg_cost: 12.5 })).toBe(12.5);
    expect(knownCost({ avg_cost: 12.5 })).toBe(12.5);
  });
  it("leaves the line BLANK for a never-priced product (never a silent 0)", () => {
    expect(knownCost({ cost_price: 0, avg_cost: 0 })).toBe("");
    expect(knownCost({})).toBe("");
    expect(knownCost(null)).toBe("");
    expect(knownCost(undefined)).toBe("");
  });
  it("leaves the line BLANK when the cost is hidden from the role (undefined)", () => {
    expect(knownCost({ cost_price: undefined, avg_cost: undefined })).toBe("");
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

// B-01 follow-up: a similar ("unsure") name must never be matched for the user. The review used to
// preselect the first candidate, so a brand-new "QA Free thing" booked onto "QA Wire". These guard
// both the stock-posting screen and the purchase-order import.
describe("never guess the product for a similar name", () => {
  it("a similar name starts with nothing chosen (must be picked)", () => {
    expect(initialChoice("unsure", null)).toBe("");
    expect(needsChoice({ match_status: "unsure", chosen: "" })).toBe(true);
  });
  it("picking a candidate clears the block and is not treated as new", () => {
    expect(needsChoice({ match_status: "unsure", chosen: "cand-1" })).toBe(false);
    expect(isNewChoice("cand-1")).toBe(false);
  });
  it("choosing '+ Create new' on an unsure row creates a product and does not block", () => {
    expect(needsChoice({ match_status: "unsure", chosen: "__new__" })).toBe(false);
    expect(isNewChoice("__new__")).toBe(true);
  });
  it("an exact match still chooses itself and says match (not new, not blocked)", () => {
    expect(initialChoice("matched", "p7")).toBe("p7");
    expect(needsChoice({ match_status: "matched", chosen: "p7" })).toBe(false);
    expect(isNewChoice("p7")).toBe(false);
  });
  it("a genuinely new name is new; an unchosen name is NOT new (never auto-creates)", () => {
    expect(initialChoice("new", null)).toBe("__new__");
    expect(isNewChoice("__new__")).toBe(true);
    expect(isNewChoice("")).toBe(false);          // unchosen ≠ new: must not create a product
  });
  it("a kept choice (back → edit → review on an unchanged row) survives the round trip", () => {
    expect(initialChoice("unsure", null, "cand-2")).toBe("cand-2");
    expect(initialChoice("unsure", null, "")).toBe("");        // kept 'unchosen' stays unchosen
  });
  it("an exact match wins over a kept 'create new' or a kept 'unchosen' — never books a duplicate (B1)", () => {
    // Re-reviewing after a product with this exact name now exists must snap onto it, not create a
    // second one, whatever the row was left at before.
    expect(initialChoice("matched", "p1", "__new__")).toBe("p1");
    expect(initialChoice("matched", "p1", "")).toBe("p1");
  });
});
