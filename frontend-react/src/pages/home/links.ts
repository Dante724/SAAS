// Where each number on Home opens: the list or report behind it, with the same period and branch.
// The branch travels by itself (the picker adds location_id to every request); the dates go in the link.
// A target this person can't open gives no link at all: the number is then plain text.
import { getLocationScope } from "../../api/client";
import { hasFeature, navAllowed, NAV_FEATURE, type Me } from "../../context/Me";

export type Dates = { from?: string; to?: string };
const q = (path: string, params: Record<string, string | undefined>) => {
  const p = new URLSearchParams();
  Object.entries(params).forEach(([k, v]) => { if (v) p.set(k, v); });
  const s = p.toString();
  return s ? `${path}?${s}` : path;
};
export const links = {
  group: (g: string) => q("/orders", { group: g }),
  quick: (k: string) => q("/orders", { quick: k }),
  finished: (d: Dates) => q("/orders", { closed_from: d.from, closed_to: d.to }),
  created: (d: Dates) => q("/orders", { created_from: d.from, created_to: d.to }),
  assignee: (id: string | null) => q("/orders", { assignee: id || "__none", quick: "open" }),
  invoices: (status: "unpaid" | "overdue") => q("/invoices", { status }),
  lowStock: () => q("/inventory", { avail: "low" }),
  report: (report: string, d: Dates, basis?: "earned") => q("/reports", { report, from: d.from, to: d.to, location: getLocationScope() || undefined, basis }),
  reports: () => "/reports",
  finance: () => "/finance",
  /** Finance › Profit & loss on these dates: its "profit before tax" is Home's profit. */
  profitLoss: (d: Dates) => q("/finance", { tab: "pnl", from: d.from, to: d.to }),
};

/** May this person open `to`? The same rule as the menu and the route guard, plus the role's report list. */
export function mayOpen(me: Me | null, can: (code?: string) => boolean, to: string | null | undefined): boolean {
  if (!to) return false;
  const [path, query = ""] = to.split("?");
  const area = "/" + (path.split("/")[1] || "");
  if (NAV_FEATURE[area] && !hasFeature(me, NAV_FEATURE[area])) return false;
  if (!navAllowed(can, area)) return false;
  if (area === "/orders" && new URLSearchParams(query).get("quick") === "messages" && !can("can_view_chats")) return false;
  if (area === "/reports") {
    const report = new URLSearchParams(query).get("report");
    if (report && me?.report_keys && !me.report_keys.includes(report)) return false;
  }
  return true;
}
