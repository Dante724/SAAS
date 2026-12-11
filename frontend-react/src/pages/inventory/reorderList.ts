// P3-10: the reorder list for one branch says what to buy and why. Plain, short text.

export type WaitingJob = { id: string; order_number: string; qty: number };
export type ReorderRow = {
  id: string; name: string; sku?: string | null;
  available: number; min_stock: number; suggested_qty: number;
  reasons: ("jobs" | "low")[]; waiting_qty: number; waiting_jobs: WaitingJob[];
  on_order: number; open_drafts: { id: string; po_number: string }[];
  supplier_id: string | null; supplier_name: string | null;
  unit_cost?: number; est_cost?: number;
};

const n = (x: number) => String(Math.round(x * 100) / 100);

/** "Buy 3 — 2 jobs are waiting for this part" (the jobs themselves are linked beside it). */
export function jobsReason(r: Pick<ReorderRow, "suggested_qty" | "waiting_jobs">): string {
  const k = r.waiting_jobs.length;
  const jobs = `${k} job${k === 1 ? " is" : "s are"} waiting for this part`;
  return r.suggested_qty > 0 ? `Buy ${n(r.suggested_qty)} — ${jobs}` : jobs[0].toUpperCase() + jobs.slice(1);
}

/** The low-stock reason, as before: at or below the minimum. */
export function lowReason(r: Pick<ReorderRow, "available" | "min_stock">): string {
  if (!r.min_stock) return r.available > 0 ? `${n(r.available)} left` : "Out of stock";
  return `Below minimum: ${n(r.available)} of ${n(r.min_stock)}`;
}

/** What's already coming, or null. */
export function onOrderNote(r: Pick<ReorderRow, "on_order" | "open_drafts">): string | null {
  if (r.open_drafts.length) return `On draft ${r.open_drafts.map((d) => d.po_number).join(", ")}`;
  if (r.on_order > 0) return `${n(r.on_order)} already on order`;
  return null;
}

export const NOTHING_TO_BUY = "Nothing to buy. It's already on order.";
export const PICK_SUPPLIER = "Pick a supplier to order it.";

/** Can this row go on a new draft? Not when there's nothing to buy, or it's already on an open
 *  draft at the branch (the server would skip it: one draft per part). */
export const orderable = (r: ReorderRow) => r.suggested_qty > 0 && r.open_drafts.length === 0;

/** Why a row can't be ticked, or undefined. */
export function blockedReason(r: ReorderRow, picked: Record<string, string>): string | undefined {
  if (r.open_drafts.length) return `On draft ${r.open_drafts.map((d) => d.po_number).join(", ")}`;
  if (r.suggested_qty <= 0) return NOTHING_TO_BUY;
  if (!rowSupplier(r, picked)) return PICK_SUPPLIER;
  return undefined;
}

/** The supplier a row will be ordered from: its default, or the one the user picked. */
export const rowSupplier = (r: ReorderRow, picked: Record<string, string>) => r.supplier_id || picked[r.id] || "";

/** How many draft purchase orders the chosen rows make: one per supplier. */
export function draftCount(rows: ReorderRow[], sel: Record<string, boolean>, picked: Record<string, string>): number {
  return new Set(rows.filter((r) => sel[r.id] && orderable(r) && rowSupplier(r, picked)).map((r) => rowSupplier(r, picked))).size;
}

/** The button's words: "Make draft purchase order", or "Make 2 draft purchase orders". */
export const makeDraftLabel = (count: number) => (count > 1 ? `Make ${count} draft purchase orders` : "Make draft purchase order");
