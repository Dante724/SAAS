import { describe, it, expect } from "vitest";
import { changedFields, loadedClientFields } from "./changedFields";

describe("changedFields", () => {
  it("returns only loaded fields that changed", () => {
    const loaded = new Set(["a", "b", "c"]);
    expect(changedFields({ a: 1, b: "x", c: { k: 1 } }, { a: 1, b: "y", c: { k: 1 }, d: null }, loaded)).toEqual({ b: "y" });
  });
  it("treats undefined and null alike", () => {
    expect(changedFields({ a: undefined }, { a: null }, new Set(["a"]))).toEqual({});
  });
  it("never sends a field that wasn't loaded, even if edited", () => {
    expect(changedFields({ tax_id: null }, { tax_id: "X" }, new Set())).toEqual({});
  });
  it("hidden contact fields don't count as loaded", () => {
    const f = loadedClientFields({ id: "c1", name: "A", phone: null, tax_id: null, client_info_hidden: true });
    expect(f.has("name")).toBe(true);
    expect(f.has("phone")).toBe(false);
    expect(f.has("tax_id")).toBe(false);
    expect(loadedClientFields({ tax_id: null, client_info_hidden: false }).has("tax_id")).toBe(true);
  });
});
