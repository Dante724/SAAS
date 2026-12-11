import type { PO } from "./types";

// P2-06: only DRAFT purchase orders of one supplier merge (the server also wants one receiving
// location and says so if not). What's greyed says why, in a sentence, instead of hiding.
export const isDraftPO = (po: PO) => (po.status || "draft").toLowerCase() === "draft";

export const NOT_DRAFT_REASON = "Only draft POs can be merged. This one has been placed.";

export function poMergeBlock(selected: PO[]): string | null {
  if (selected.length < 2) return "Select two or more draft POs from the same supplier to merge them.";
  if (selected.some((p) => !isDraftPO(p))) return "Only draft POs can be merged.";
  if (new Set(selected.map((p) => p.supplier_id || "")).size > 1) return "These POs are from different suppliers. Only one supplier's drafts can be merged.";
  return null;
}

/* The reason under a placed PO's greyed checkbox, shown inline once a merge is being picked
   (something is ticked); the plain list stays quiet. */
export function notDraftNote(po: PO, merging: boolean): string | null {
  return merging && !isDraftPO(po) ? NOT_DRAFT_REASON : null;
}
