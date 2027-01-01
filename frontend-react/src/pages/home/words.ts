// The words Home says: the sentence on top, short amounts for a chart axis, comparisons.
// Kept apart from the screens so the wording can be tested on its own.
import { currencySymbol, money, symbolGap } from "../orders/types";
import { laborWord } from "../../lib/labor";
import type { Period, SentenceData, Team } from "./types";

/** "₹1.35M", "₹500k", "₹900": an amount short enough for a chart axis, in the shop's currency. */
export function shortMoney(n: number): string {
  const s = currencySymbol(), a = Math.abs(n), sign = n < 0 ? "−" : "";
  const cut = (v: number) => String(Math.round(v * 100) / 100).replace(/\.0+$/, "");
  const body = a >= 1e9 ? `${cut(a / 1e9)}B` : a >= 1e6 ? `${cut(a / 1e6)}M` : a >= 1e3 ? `${cut(Math.round(a / 100) / 10)}k` : String(Math.round(a));
  return `${sign}${s}${symbolGap(s)}${body}`;
}
export const shortNumber = (n: number) => (Math.abs(n) >= 1e6 ? `${Math.round(n / 1e5) / 10}M` : Math.abs(n) >= 1e4 ? `${Math.round(n / 100) / 10}k` : String(Math.round(n)));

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
const typeName = (key: string) => (key === "labour" || key === "labor" ? laborWord(true) : key === "counter" ? "counter sales" : key === "parts" ? "parts" : key.replace(/_/g, " "));
export const salesTypeLabel = (key: string) => (key === "labour" ? laborWord() : key === "counter" ? "Counter sales" : "Parts");

/** The one sentence on top of Overview. `own` = this person's own jobs ("You finished …"). */
export function overviewSentence(s: SentenceData, period: Period, own = false): string {
  const w = periodWords(period);
  const from = s.driver ? `, mostly from ${s.driver.kind === "type" ? typeName(s.driver.name) : s.driver.name}` : "";
  if (s.measure === "jobs") {
    const n = Math.abs(Math.round(s.change)), who = own ? "You finished" : "The shop finished";
    if (!s.previous_exists) return n > 0 ? `${who} ${n} ${n === 1 ? "job" : "jobs"} so far ${w.now}.` : own ? `You haven't finished a job yet ${w.now}.` : `No jobs finished yet ${w.now}.`;
    if (s.direction === "same" || n === 0) return `${who} as many jobs ${w.now} as ${w.beforeSoFar}.`;
    return `${who} ${n} ${s.direction === "up" ? "more" : "fewer"} ${n === 1 ? "job" : "jobs"} ${w.now} than ${w.beforeSoFar}.`;
  }
  // Nothing earlier to compare with (a new shop, or the first day of a month): say what there is.
  if (!s.previous_exists) return s.change > 0 ? `${money(Math.round(s.change))} in sales so far ${w.now}.` : `No sales yet ${w.now}.`;
  if (s.direction === "same") return `Sales are level with ${w.beforeSoFar}.`;
  const pct = s.change_pct == null ? null : Math.abs(Math.round(s.change_pct));
  if (s.direction === "up") return `Sales are up ${pct == null ? money(Math.abs(s.change)) : `${pct}%`} ${w.now}${from}.`;
  // Behind is said calmly: a small gap is "a little behind".
  if (pct != null && pct < 10) return `Sales are a little behind ${w.before}${s.driver ? `, mostly ${s.driver.kind === "type" ? typeName(s.driver.name) : s.driver.name}` : ""}.`;
  return `Sales are down ${pct == null ? money(Math.abs(s.change)) : `${pct}%`} on ${w.beforeSoFar}${s.driver ? `, mostly ${s.driver.kind === "type" ? typeName(s.driver.name) : s.driver.name}` : ""}.`;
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
