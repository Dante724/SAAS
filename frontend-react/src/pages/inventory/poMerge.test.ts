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

describe("notDraftNote (P2-06 review: the reason shows inline, not only as a tooltip)", () => {
  it("names the reason under a placed PO while a merge is being picked", async () => {
    const { notDraftNote, NOT_DRAFT_REASON } = await import("./poMerge");
    expect(notDraftNote({ id: "a", status: "ordered" } as any, true)).toBe(NOT_DRAFT_REASON);
  });
  it("says nothing for drafts, or before anything is ticked (no noise on the plain list)", async () => {
    const { notDraftNote } = await import("./poMerge");
    expect(notDraftNote({ id: "a", status: "draft" } as any, true)).toBeNull();
    expect(notDraftNote({ id: "a", status: "received" } as any, false)).toBeNull();
  });
});
