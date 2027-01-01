import { fmtShop } from "./shopTime";

// Filters a link can carry to Work orders (the numbers on Home and the rows in Needs you).
// They stay in the address while they apply; clearing them removes them from the address.
export const ORDER_LINK_KEYS = ["group", "quick", "created_from", "created_to", "closed_from", "closed_to"] as const;
const GROUP: Record<string, string> = { new: "Waiting to start", in_progress: "Being worked on", pending: "Waiting", waiting: "Waiting", ready: "Ready for pickup" };
const QUICK: Record<string, string> = { due_today: "Due today", messages: "Unread customer messages", stuck: "5 days or more in one status", quotes: "Estimates waiting 2 days or more" };
const DAY = /^\d{4}-\d{2}-\d{2}$/;
const GROUPS = /^[a-z_]+(,[a-z_]+)*$/;

export type OrderLink = { params: Record<string, string>; label: string };

const span = (a: string, b: string) => {
  const f = (d: string) => fmtShop(d, "UTC") || d;   // a plain day: no time zone moves it
  return a === b ? f(a) : `${f(a)} to ${f(b)}`;
};

/** Reads the link filters out of the address. Anything malformed is ignored, never sent to the server. */
export function orderLink(sp: URLSearchParams): OrderLink | null {
  const params: Record<string, string> = {}, parts: string[] = [];
  const group = sp.get("group") || "";
  if (GROUPS.test(group)) { params.group = group; parts.push(group.split(",").map((g) => GROUP[g] || g.replace(/_/g, " ")).join(", ")); }
  const quick = sp.get("quick") || "";
  if (QUICK[quick]) { params.quick = quick; parts.push(QUICK[quick]); }
  for (const kind of ["created", "closed"] as const) {
    const a = sp.get(`${kind}_from`) || "", b = sp.get(`${kind}_to`) || "";
    if (DAY.test(a) && DAY.test(b) && a <= b) {
      params[`${kind}_from`] = a; params[`${kind}_to`] = b;
      if (kind === "created") params.is_estimate = "false";
      parts.push(`${kind === "created" ? "Came in" : "Finished"} ${span(a, b)}`);
    }
  }
  return parts.length ? { params, label: parts.join(", ") } : null;
}

export const INVOICE_STATUS: Record<string, string> = { unpaid: "Unpaid invoices", overdue: "Overdue invoices" };

/** A report link: /reports?report=KEY&from=&to=&location=. Dates are used only as a valid pair. */
export function reportLink(sp: URLSearchParams): { report: string; from?: string; to?: string; location?: string; basis?: "created" | "earned" } | null {
  const report = sp.get("report") || "";
  if (!/^[a-z0-9_]+$/.test(report)) return null;
  const a = sp.get("from") || "", b = sp.get("to") || "", ok = DAY.test(a) && DAY.test(b) && a <= b;
  // basis: which day puts a job in the period (the day it came in, or the day it was earned, as Home counts).
  const basis = sp.get("basis");
  return { report, ...(ok ? { from: a, to: b } : {}), ...(sp.get("location") ? { location: sp.get("location")! } : {}), ...(basis === "created" || basis === "earned" ? { basis } : {}) };
}
