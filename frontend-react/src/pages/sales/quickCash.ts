// The amounts a customer is likely to hand over: the exact one, then the next ones that notes make.
import { round2 } from "./types";

/** Notes in daily use, without the small ones nobody rounds to. */
const NOTES: Record<string, number[]> = {
  INR: [10, 20, 50, 100, 200, 500], USD: [5, 10, 20, 50, 100], CAD: [5, 10, 20, 50, 100], AUD: [5, 10, 20, 50, 100], NZD: [5, 10, 20, 50, 100],
  EUR: [5, 10, 20, 50, 100, 200], GBP: [5, 10, 20, 50], AED: [5, 10, 20, 50, 100, 200, 500, 1000],
};

export function quickCash(due: number, currency?: string | null): number[] {
  const exact = round2(due);
  if (!(exact > 0)) return [];
  // a currency not listed: 5, 10, 20, 50 and 100 in the size of the amount
  const size = 10 ** Math.max(0, Math.floor(Math.log10(exact)) - 1);
  const notes = NOTES[(currency || "").toUpperCase()] || [5, 10, 20, 50, 100].map((n) => n * size);
  // Only round sums: 1,240 is paid with 1,300 or 1,500, not with 1,250 (small notes) or 1,400 (a pile of 200s).
  const fit = notes.filter((n) => n >= exact || (n >= exact * 0.05 && !String(n).startsWith("2")));
  const sums = (fit.length ? fit : notes.slice(-1)).map((n) => Math.ceil(exact / n) * n).filter((n) => n > exact);
  return [exact, ...[...new Set(sums)].sort((a, b) => a - b).slice(0, 2)];
}
