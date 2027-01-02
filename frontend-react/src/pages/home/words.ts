// The words Home says: the sentence on top, short amounts for a chart axis, comparisons.
// Kept apart from the screens so the wording can be tested on its own.
import { accountSymbol, currencySymbol, money, symbolGap } from "../orders/types";
import { laborWord } from "../../lib/labor";
import type { Period, SentenceData, Team, Unconverted } from "./types";

/** "₹1.35M", "₹500k", "₹900": an amount short enough for a chart axis, in the shop's currency. */
export function shortMoney(n: number): string {
  const s = currencySymbol(), a = Math.abs(n), sign = n < 0 ? "−" : "";
  return `${sign}${s}${symbolGap(s)}${shortBody(a, 1e3)}`;
}
/** 1,500 as "1.5k". The unit is chosen after rounding, so 999,999 reads "1M" and never "1000k". */
function shortBody(a: number, from: number): string {
  const cut = (v: number) => String(Math.round(v * 100) / 100).replace(/\.0+$/, "");
  if (a < from) return String(Math.round(a));
  const k = Math.round(a / 100) / 10;
  if (a < 1e6 && k < 1000) return `${cut(k)}k`;
  const m = a < 1e6 ? 1 : cut(a / 1e6);
  if (a < 1e9 && Number(m) < 1000) return `${m}M`;
  return `${a < 1e9 ? 1 : cut(a / 1e9)}B`;
}
export const shortNumber = (n: number) => `${n < 0 ? "-" : ""}${shortBody(Math.abs(n), 1e4)}`;

/** "this month" and what it is compared with, "last month". */
export function periodWords(p: Period): { now: string; before: string; beforeSoFar: string } {
  switch (p) {
    case "today": return { now: "today", before: "yesterday", beforeSoFar: "yesterday by this time" };
    case "7d": return { now: "in the last 7 days", before: "the 7 days before", beforeSoFar: "the 7 days before" };
    case "30d": return { now: "in the last 30 days", before: "the 30 days before", beforeSoFar: "the 30 days before" };
    case "month": return { now: "this month", before: "last month", beforeSoFar: "last month by this day" };
    default: return { now: "in this period", before: "the period before", beforeSoFar: "the period before" };
  }
}
export const PERIOD_LABEL: Record<Period, string> = { today: "Today", "7d": "Last 7 days", "30d": "Last 30 days", month: "This month", custom: "Custom dates" };

const plural = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;
/** Money on Home is whole: a boss reads ₹108,557, not ₹108,557.46. */
export const wholeMoney = (n: number | null | undefined, symbol?: string) => money(Math.round(Number(n) || 0), symbol);

/** When a job is due, on the shop's own clock (a due time is stored as the shop's wall time, never shifted):
 *  only the time today, "Yesterday" or "Tomorrow" beside today, else the date. */
export function dueWords(iso: string, today: string, locale?: string): string {
  const m = /^(\d{4})-(\d{2})-(\d{2})(?:T(\d{2}):(\d{2}))?/.exec(iso);
  if (!m) return "";
  const at = new Date(Date.UTC(+m[1], +m[2] - 1, +m[3], +(m[4] || 0), +(m[5] || 0)));
  const [ty, tm, td] = today.split("-").map(Number);
  const days = Math.round((Date.UTC(+m[1], +m[2] - 1, +m[3]) - Date.UTC(ty, (tm || 1) - 1, td || 1)) / 86400000);
  const time = m[4] ? at.toLocaleTimeString(locale || [], { hour: "numeric", minute: "2-digit", timeZone: "UTC" }) : "";
  const day = days === 0 ? "" : days === -1 ? "Yesterday" : days === 1 ? "Tomorrow" : at.toLocaleDateString(locale || [], { month: "short", day: "numeric", timeZone: "UTC", ...(+m[1] === ty ? {} : { year: "numeric" }) });
  return [day, time].filter(Boolean).join(", ") || "Today";
}

/** One wording for the same thing everywhere on Home: the sentence says "8 jobs are late", so the row does too. */
export function feedTitle(it: { key: string; count?: number; title: string }): string {
  const c = it.count;
  if (c == null) return it.title;
  const are = c === 1 ? "is" : "are";
  switch (it.key) {
    case "overdue": return `${plural(c, "job")} ${are} late`;
    case "messages": return `${plural(c, "customer")} ${are} waiting for a reply`;
    case "ready": return `${plural(c, "job")} ${are} ready for pickup`;
    case "urgent": return `${plural(c, "urgent job")} ${are} open`;
    case "unpaid": return `${plural(c, "invoice")} ${are} unpaid`;
    case "tasks": return `${plural(c, "task")} ${are} open`;
    case "inquiries": return `${plural(c, "inquiry", "inquiries")} ${are} waiting for an answer`;
    default: return it.title;
  }
}
const typeName = (key: string) => (key === "labour" || key === "labor" ? laborWord(true) : key === "counter" ? "counter sales" : key === "parts" ? "parts" : key.replace(/_/g, " "));
export const salesTypeLabel = (key: string) => (key === "labour" ? laborWord() : key === "counter" ? "Counter sales" : "Parts");

const started = (p: Period) => (p === "month" ? "The month has just started. " : p === "today" ? "The day has just started. " : "");
/** The one sentence on top of Overview. `own` = this person's own jobs ("You finished …"). */
export function overviewSentence(s: SentenceData, period: Period, own = false): string {
  const w = periodWords(period);
  const what = s.driver ? (s.driver.kind === "type" ? typeName((s.driver.key || s.driver.name).toLowerCase()) : s.driver.name) : "";
  const from = what ? `, mostly from ${what}` : "";
  if (s.measure === "jobs") {
    const n = Math.abs(Math.round(s.change)), who = own ? "You finished" : "The shop finished";
    if (!s.previous_exists) return `${started(period)}${n > 0 ? `${n} ${n === 1 ? "job" : "jobs"} finished so far.` : "No jobs finished yet."}`;
    if (s.direction === "same" || n === 0) return `${who} as many jobs ${w.now} as ${w.beforeSoFar}.`;
    return `${who} ${n} ${s.direction === "up" ? "more" : "fewer"} ${n === 1 ? "job" : "jobs"} ${w.now} than ${w.beforeSoFar}.`;
  }
  // Nothing earlier to compare with (a new shop, or the first day of a month): say what there is.
  if (!s.previous_exists) return `${started(period)}${s.change > 0 ? `${money(Math.round(s.change))} in sales so far.` : "No sales yet."}`;
  if (s.direction === "same") return `Sales are level with ${w.beforeSoFar}.`;
  const pct = s.change_pct == null ? null : Math.abs(Math.round(s.change_pct));
  if (s.direction === "up") return `Sales are up ${pct == null ? money(Math.abs(s.change)) : `${pct}%`} ${w.now}${from}.`;
  // Behind is said calmly: a small gap is "a little behind".
  if (pct != null && pct < 10) return `Sales are a little behind ${w.before}${what ? `, mostly ${what}` : ""}.`;
  return `Sales are down ${pct == null ? money(Math.abs(s.change)) : `${pct}%`} on ${w.beforeSoFar}${what ? `, mostly ${what}` : ""}.`;
}

/** The quieter line under the sentence: the one next thing worth doing. */
export function nextLine(n: NonNullable<SentenceData["next"]>): string {
  const c = n.count, are = c === 1 ? "is" : "are";
  switch (n.kind) {
    case "quotes": return `${plural(c, "quote")}${n.amount != null ? ` worth ${money(n.amount)}` : ""} ${are} waiting for an answer.`;
    case "late": return `${plural(c, "job")} ${are} late.`;
    case "ready": return `${plural(c, "job")} ${are} ready and the customer hasn't been told.`;
    case "overdue": return `${plural(c, "invoice")} ${are} past due${n.amount != null ? `, ${money(n.amount)} in all` : ""}.`;
    default: return n.label ? `${n.label} has waited for a part.` : `${plural(c, "job")} ${are} waiting for a part.`;
  }
}

const first = (name: string) => name.trim().split(/\s+/)[0] || name;
/** The Team sentence: kind and factual about people. */
export function teamSentence(s: NonNullable<Exclude<Team["sentence"], { error: true }>>): string {
  const a = s.most_finished ? `${first(s.most_finished.name)} finished the most jobs.` : "";
  const b = s.came_back ? `${first(s.came_back.name)} has ${plural(s.came_back.count, "job")} that came back, worth a look together.` : "";
  return [a, b].filter(Boolean).join(" ");
}

/** "2.8 days", "5 hours": how long a repair takes. */
export function repairTime(hours: number | null | undefined): string {
  if (hours == null) return "Not enough jobs yet";
  if (hours < 24) return plural(Math.max(1, Math.round(hours)), "hour");
  const d = Math.round(hours / 2.4) / 10;
  return `${d} ${d === 1 ? "day" : "days"}`;
}

/** "₹96,000 ahead of last month", said calmly when behind. */
export function aheadWords(total: number, before: number | null, period: Period, fmt: (n: number) => string): { text: string; good: boolean } | null {
  if (before == null || before === 0) return null;   // nothing earlier to be ahead of (a new shop, or the first hours of a period)
  const w = periodWords(period), d = total - before;
  if (Math.round(d) === 0) return { text: `Level with ${w.before}`, good: false };
  return d > 0 ? { text: `${fmt(d)} ahead of ${w.before}`, good: true } : { text: `${fmt(-d)} behind ${w.before} so far`, good: false };
}
export const pct = (n: number) => `${Math.round(n)}%`;
export { plural, first };

/** With one location picked: the shop's costs that belong to no location are not in its profit. Short: it
 *  shares one line with the forecast note on Overview, which must not grow at 1280 wide. */
export const shopCostsLeftOut = (n: number | null | undefined): string | null => (n && n > 0 ? `Shop-wide costs are left out: ${wholeMoney(n)}.` : null);
/** Money the figure leaves out because its currency has no exchange rate: said beside the figure. */
export function leftOut(u: Unconverted[] | null | undefined): string | null {
  if (!u?.length) return null;
  return `Not included, no exchange rate: ${u.map((x) => wholeMoney(x.amount, x.symbol || accountSymbol(x.code))).join(", ")}. Add a rate in Settings › Currencies.`;
}
