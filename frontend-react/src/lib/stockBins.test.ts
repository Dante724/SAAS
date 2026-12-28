import { describe, expect, it } from "vitest";
import { byLocation, fitPicks, heldAt, pickedQty, pickProblem, picksLabel, rowLabel } from "./stockBins";

const rows = [
  { location: "Main", location_id: "L1", bin_id: "a", bin: "A1", available: 2, reserved: 1, value: 20 },
  { location: "Main", location_id: "L1", bin_id: "b", bin: "B1", available: 5, reserved: 0, value: 50 },
  { location: "Main", location_id: "L1", bin_id: null, bin: null, available: 1, reserved: 0, value: 10 },
  { location: "Annex", location_id: "L2", bin_id: "c", bin: "C1", available: 4, reserved: 0, value: null },
  { location: "Main", location_id: "L1", bin_id: "e", bin: "Empty", available: 0, reserved: 0, value: 0 },
];
const held = heldAt(rows, "L1");
const at = (bin_id: string | null, qty: number) => ({ bin_id, qty });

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
  it("lists what a location holds, no-bin stock first, then the fullest bin", () => {
    expect(held.map((h) => h.bin_id)).toEqual([null, "b", "a"]);
    expect(heldAt(rows, "L2").map((h) => h.bin_id)).toEqual(["c"]);
  });
  it("adds up rows of stock in no bin", () => {
    expect(heldAt([rows[2], { ...rows[2], available: 3 }], "L1")).toEqual([expect.objectContaining({ bin_id: null, available: 4 })]);
  });
  it("prefills in the order the server draws", () => {
    expect(fitPicks(undefined, held, 1)).toEqual([at(null, 1)]);
    expect(fitPicks(undefined, held, 7)).toEqual([at(null, 1), at("b", 5), at("a", 1)]);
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
  it("a short bin says so", () => {
    expect(pickProblem(held, [at("a", 3)], 3)).toBe("Only 2 in A1, not 3.");
    expect(pickProblem(held, [at(null, 2)], 2)).toBe("Only 1 outside a bin, not 2.");
    expect(pickProblem(held, [at("a", 2)], 2)).toBeNull();
    expect(pickProblem(held, [at("a", 2)], 3)).toBe("Choose the bin for 1 more.");
  });
  it("names the bins of a line", () => {
    expect(picksLabel(held, [at("a", 2)])).toBe("A1");
    expect(picksLabel(held, [at("a", 2), at(null, 1)])).toBe("A1 (2), Not in a bin (1)");
  });
});
