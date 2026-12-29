// A3 — a pasted MPN column maps to the MPN field (it used to be swallowed as Code / SKU).
import { describe, it, expect } from "vitest";
import { analyzePaste, gridToRows, headerFieldFor, mergeRemap, FIELD_ORDER,
  postingCost, costSource, bookedCost, initialChoice, needsChoice, isNewChoice } from "./pasteMap";

describe("pasteMap MPN", () => {
  it("recognises MPN headers as their own field", () => {
    for (const h of ["MPN", "Mfr. Part #", "Manufacturer Part Number", "MFG PN", "OEM part#"]) expect(headerFieldFor(h)).toBe("mpn");
    expect(headerFieldFor("SKU")).toBe("code");
    expect(headerFieldFor("Barcode")).toBe("code");
    expect(FIELD_ORDER).toContain("mpn");
  });

  it("keeps SKU and MPN apart in a pasted sheet", () => {
    const { grid, map, hadHeader } = analyzePaste("SKU\tMPN\tName\tQty\tCost\nSCR-13\t661-12345\tiPhone 13 Screen\t4\t60.50");
    expect(hadHeader).toBe(true);
    expect(map).toEqual(["code", "mpn", "name", "qty", "cost"]);
    expect(gridToRows(grid, map)).toEqual([{ code: "SCR-13", mpn: "661-12345", name: "iPhone 13 Screen", qty: 4, purchase_price: 60.5, markup_pct: 0 }]);
  });

  it("keeps a row that only has an MPN", () => {
    // no cost column → purchase_price stays blank ("") so the server uses the last known cost (B-01)
    expect(gridToRows([["661-1", "2"]], ["mpn", "qty"])).toEqual([{ code: "", mpn: "661-1", name: "", qty: 2, purchase_price: "", markup_pct: 0 }]);
  });

  it("remapping a column to MPN keeps hand edits elsewhere", () => {
    const grid = [["A-1", "Screen", "3"]];
    const oldMap = ["code", "name", "qty"] as const;
    const edited = [{ ...gridToRows(grid, [...oldMap])[0], name: "Screen (edited)" }];
    const out = mergeRemap(grid, [...oldMap], ["mpn", "name", "qty"], edited);
    expect(out[0]).toMatchObject({ code: "", mpn: "A-1", name: "Screen (edited)" });
  });
});

describe("pasteMap product type (16a)", () => {
  it("maps a Type header and carries the cell onto the row", () => {
    expect(headerFieldFor("Product type")).toBe("type");
    expect(FIELD_ORDER).toContain("type");
    const { grid, map, hadHeader } = analyzePaste("SKU\tName\tQty\tType\nPX8\tPixel 8\t2\tIMEI\nGLU\tGlue\t5\texpiry");
    expect(hadHeader).toBe(true);
    const rows = gridToRows(grid, map);
    expect(rows[0]).toMatchObject({ code: "PX8", qty: 2, product_type: "IMEI" });
    expect(rows[1].product_type).toBe("expiry");
  });
  it("a sheet without a Type column leaves it unset", () => {
    const { grid, map } = analyzePaste("SKU\tName\tQty\nA-1\tScreen\t3");
    expect(gridToRows(grid, map)[0].product_type).toBeUndefined();
  });
});

describe("pasteMap file upload + serials", () => {
  it("uses the server's suggested (remembered per supplier) mapping and drops duplicates", async () => {
    const { fileToGrid, mapByHeader } = await import("./pasteMap");
    const { grid, map } = fileToGrid(["Part No", "Desc", "Qty", "Serials", "Desc 2"], [["SCR-1", "Screen", "2", "X1, X2", "x"]],
      { "Part No": "code", Desc: "name", Qty: "qty", Serials: "serials", "Desc 2": "name" });
    expect(map).toEqual(["code", "name", "qty", "serials", "ignore"]);
    expect(gridToRows(grid, map)[0]).toMatchObject({ code: "SCR-1", name: "Screen", qty: 2, serials: "X1, X2" });
    expect(mapByHeader(["Part No", "Desc", "Qty", "Serials", "Desc 2"], map)).toEqual({ "Part No": "code", Desc: "name", Qty: "qty", Serials: "serials", "Desc 2": "ignore" });
  });

  it("falls back to header synonyms and splits serials", async () => {
    const { fileToGrid, splitSerials } = await import("./pasteMap");
    expect(fileToGrid(["SKU", "IMEI"], [], {}).map).toEqual(["code", "serials"]);
    expect(splitSerials("A1, A2;A3\nA4 |  ")).toEqual(["A1", "A2", "A3", "A4"]);
    expect(splitSerials(undefined)).toEqual([]);
  });

  it("a remembered mapping beats a header guess", async () => {
    const { fileToGrid } = await import("./pasteMap");
    expect(fileToGrid(["Cost", "Net"], [], { Net: "cost" }).map).toEqual(["ignore", "cost"]);
    expect(fileToGrid(["SKU", "Name"], [], { SKU: "ignore" }).map).toEqual(["ignore", "name"]);
  });

  it("leaves serials off rows when no column maps to it", () => {
    expect(gridToRows([["A", "1"]], ["code", "qty"])[0]).not.toHaveProperty("serials");
  });
});

describe("pasteMap numbers: thousands in money columns only", () => {
  it("toNum: a single '.' + three digits is thousands for money, a decimal for anything else", async () => {
    const { toNum } = await import("./pasteMap");
    expect(toNum("1.500", true)).toBe(1500);
    expect(toNum("1.500.000", true)).toBe(1500000);
    expect(toNum("1.500,25", true)).toBe(1500.25);
    expect(toNum("1,500.25", true)).toBe(1500.25);
    expect(toNum("12,50", true)).toBe(12.5);
    expect(toNum("12.50", true)).toBe(12.5);
    expect(toNum("12.5", true)).toBe(12.5);
    expect(toNum("1,500", true)).toBe(1500);
    expect(toNum("$1.299", true)).toBe(1299);
    // quantities / percentages: unchanged
    expect(toNum("1.500")).toBe(1.5);
    expect(toNum("12,5")).toBe(12.5);
  });

  it("gridToRows: cost '1.500' is 1500, qty '1.500' stays 1.5", async () => {
    const { gridToRows } = await import("./pasteMap");
    const rows = gridToRows([["SKU-1", "Screen", "1.500", "1.500"]], ["code", "name", "qty", "cost"]);
    expect(rows[0]).toMatchObject({ qty: 1.5, purchase_price: 1500 });
  });
});

describe("postingCost: blank is null, never free (B6)", () => {
  it("a blank cost becomes null (falls back on receipt), never 0", () => {
    expect(postingCost("")).toBeNull();
    expect(postingCost(null)).toBeNull();
    expect(postingCost(undefined)).toBeNull();
  });
  it("a deliberate 0 (free line) stays 0, and a typed number is kept", () => {
    expect(postingCost(0)).toBe(0);
    expect(postingCost(14.67)).toBe(14.67);
  });
});

describe("costSource / bookedCost: blank follows the chosen product (B-01)", () => {
  it("a typed cost (incl. 0) is 'typed' and books exactly that", () => {
    expect(costSource({ purchase_price: 0 })).toBe("typed");
    expect(bookedCost({ purchase_price: 5 })).toBe(5);
  });
  it("a blank row on a matched product with a last cost books the last cost", () => {
    const r = { purchase_price: "" as const, chosen: "p1", part_id: "p1", has_last_cost: true, last_cost: 9 };
    expect(costSource(r)).toBe("last_cost");
    expect(bookedCost(r)).toBe(9);
  });
  it("a blank row on a product with nothing to fall back on is 'needed'", () => {
    expect(costSource({ purchase_price: "" as const, chosen: "p1", part_id: "p1", has_last_cost: false })).toBe("needed");
  });
  it("a blank row on a brand-new product (no cost yet) is 'needed'", () => {
    expect(costSource({ purchase_price: "" as const, chosen: "__new__" })).toBe("needed");
  });
});

describe("initialChoice / needsChoice / isNewChoice: no duplicate product (B1)", () => {
  it("an exact match always chooses itself", () => {
    expect(initialChoice("matched", "p1")).toBe("p1");
  });
  it("an exact match wins even over a kept empty choice — re-review snaps onto the real product", () => {
    // left unchosen, user creates a product of that name elsewhere, comes back: must match, not dup.
    expect(initialChoice("matched", "p1", "")).toBe("p1");
    expect(initialChoice("matched", "p1", "__new__")).toBe("p1");
  });
  it("a real earlier pick on an unsure row survives Back → edit → review", () => {
    expect(initialChoice("unsure", null, "cand2")).toBe("cand2");
  });
  it("an unsure row with no kept pick starts unchosen — never guesses a candidate", () => {
    expect(initialChoice("unsure", null)).toBe("");
    expect(initialChoice("unsure", null, "")).toBe("");
  });
  it("a genuinely new name starts as __new__", () => {
    expect(initialChoice("new", null)).toBe("__new__");
  });
  it("needsChoice blocks ANY empty choice, including a matched row left empty", () => {
    expect(needsChoice({ chosen: "" })).toBe(true);
    expect(needsChoice({ chosen: "p1" })).toBe(false);
    expect(needsChoice({ chosen: "__new__" })).toBe(false);
  });
  it("only __new__ creates a product", () => {
    expect(isNewChoice("__new__")).toBe(true);
    expect(isNewChoice("p1")).toBe(false);
    expect(isNewChoice("")).toBe(false);
  });
});
