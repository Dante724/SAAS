import { describe, expect, it } from "vitest";
import { binsBlock, byLocation, fitPicks, heldAt, pickedQty, pickProblem, picksLabel, rowLabel } from "./stockBins";

const rows = [
  { location: "Main", location_id: "L1", bin_id: "a", bin: "A1", available: 2, reserved: 1, value: 20, take_order: 2 },
  { location: "Main", location_id: "L1", bin_id: "b", bin: "B1", available: 5, reserved: 0, value: 50, take_order: 1 },
  { location: "Main", location_id: "L1", bin_id: null, bin: null, available: 1, reserved: 0, value: 10, take_order: 0 },
  { location: "Annex", location_id: "L2", bin_id: "c", bin: "C1", available: 4, reserved: 0, value: null },
  { location: "Main", location_id: "L1", bin_id: "e", bin: "Empty", available: 0, reserved: 0, value: 0 },
];
const held = heldAt(rows, "L1");
const at = (bin_id: string | null, qty: number) => ({ bin_id, qty });
const auto = (bin_id: string | null, qty: number) => ({ bin_id, qty, auto: true });

describe("stock by bin", () => {
  it("labels bin rows with their bin and unbinned rows with the location", () => {
    expect(rowLabel(rows[0])).toBe("Main · A1");
    expect(rowLabel(rows[2])).toBe("Main");
  });
  it("adds the bins up per location", () => {
    expect(byLocation(rows)).toEqual([
      { location: "Main", location_id: "L1", available: 8, reserved: 1, value: 80 },
      { location: "Annex", location_id: "L2", available: 4, reserved: 0, value: null },
    ]);
  });
});

describe("choosing bins", () => {
  it("lists what a location holds in the order the server takes it", () => {
    expect(held.map((h) => h.bin_id)).toEqual([null, "b", "a"]);
    expect(heldAt(rows, "L2").map((h) => h.bin_id)).toEqual(["c"]);
  });
  it("adds up rows of stock in no bin", () => {
    expect(heldAt([rows[2], { ...rows[2], available: 3 }], "L1")).toEqual([expect.objectContaining({ bin_id: null, available: 4 })]);
  });
  it("prefills in the order the server draws", () => {
    expect(fitPicks(undefined, held, 1)).toEqual([auto(null, 1)]);
    expect(fitPicks(undefined, held, 7)).toEqual([auto(null, 1), auto("b", 5), auto("a", 1)]);
  });
  it("keeps the person's bin when the quantity changes", () => {
    expect(fitPicks([at("a", 1)], held, 2)).toEqual([at("a", 2)]);
    expect(fitPicks([at("a", 2)], held, 3)).toEqual([at(null, 1), at("a", 2)]);
    expect(fitPicks([at("b", 2), at("a", 2)], held, 3)).toEqual([at("b", 2), at("a", 1)]);
  });
  it("leaves out what the location doesn't have, and says so", () => {
    const picks = fitPicks(undefined, held, 10);
    expect(pickedQty(picks)).toBe(8);
    expect(pickProblem(held, picks, 10)).toBe("Only 8 in stock here, not 10.");
  });
  it("only bins a person chose, or emptied, stop a form", () => {
    const now = heldAt([{ ...rows[0], available: 5 }], "L1");
    expect(binsBlock(now, [auto("b", 1)], 1)).toBeNull();
    expect(binsBlock(now, [at("b", 1)], 1)).toBe("The bin you chose is empty now.");
    expect(binsBlock(now, [], 1)).toBe("Choose the bin for 1 more.");
    expect(binsBlock([], [], 1)).toBeNull();
  });
  it("a short bin says so", () => {
    expect(pickProblem(held, [at("a", 3)], 3)).toBe("Only 2 in A1, not 3.");
    expect(pickProblem(held, [at(null, 2)], 2)).toBe("Only 1 outside a bin, not 2.");
    expect(pickProblem(held, [at("a", 2)], 2)).toBeNull();
    expect(pickProblem(held, [at("a", 2)], 3)).toBe("Choose the bin for 1 more.");
  });
  it("names the bins of a line", () => {
    expect(picksLabel(held, [at("a", 2)])).toBe("A1");
    expect(picksLabel(held, [at("a", 2), at(null, 1)])).toBe("A1 (2), outside a bin (1)");
  });
  it("half a whole piece stops the save even when nobody chose the bins; metres don't", () => {
    const whole = held.map((h) => ({ ...h, whole: true }));
    expect(binsBlock(whole, [auto("b", 0.5)], 0.5)).toBe("Whole pieces only, not 0.5.");
    expect(binsBlock(held, [auto("b", 0.5)], 0.5)).toBeNull();
  });
  it("too little everywhere: says that, not that the chosen bin is empty", () => {
    expect(pickProblem([held[0]], [at("gone", 90)], 90)).toMatch(/^Only .* in stock here, not 90\.$/);
  });
});
