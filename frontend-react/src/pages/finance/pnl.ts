import { fmtDay } from "../../lib/serverTime";

// P2-07: a note the P&L marks on one of its lines ("†" on Net revenue when sale income was
// moved to another category by hand).
export type PnlFootnote = { marker: string; applies_to: string; text: string };
export const revenueMarks = (pnl: { footnotes?: PnlFootnote[] } | null) => (pnl?.footnotes || []).filter((f) => f.applies_to === "revenue");

// "Oct 1 – Oct 31, 2026": a date range in the app's one date format, the year said once when shared.
export function dayRange(from?: string | null, to?: string | null): string {
  const a = fmtDay(from), b = fmtDay(to);
  if (!a || !b) return a || b || "—";
  return `${from?.slice(0, 4) === to?.slice(0, 4) ? a.replace(/,? \d{4}$/, "") : a} – ${b}`;
}
