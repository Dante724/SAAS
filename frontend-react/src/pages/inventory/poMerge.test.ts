import { describe, it, expect } from "vitest";
import { isDraftPO, poMergeBlock } from "./poMerge";

const d = (id: string, supplier_id = "s1", status = "draft") => ({ id, supplier_id, status });

describe("Merge POs", () => {
  it("needs two drafts of one supplier, and says why otherwise", () => {
    expect(poMergeBlock([d("a")])).toMatch(/two or more/);
    expect(poMergeBlock([d("a"), d("b", "s2")])).toMatch(/different suppliers/);
    expect(poMergeBlock([d("a"), d("b", "s1", "ordered")])).toMatch(/Only draft/);
    expect(poMergeBlock([d("a"), d("b")])).toBeNull();
  });
  it("a PO with no status is a draft", () => {
    expect(isDraftPO({ id: "x" })).toBe(true);
    expect(isDraftPO({ id: "x", status: "Ordered" })).toBe(false);
  });
});
