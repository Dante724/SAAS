import { useEffect, useState } from "react";
import { api } from "../../../api/client";
import { dayDate } from "../../../lib/serverTime";
import { shopLocale, shopTodayDate } from "../../../lib/shopTime";
import type { Line } from "./line";

/** Units of a part from one place. The order's number is only sent to people who work with orders. */
export type PartFrom = {
  state: "arrived" | "held" | "ordered" | "draft" | "shelf"; qty: number;
  expected_at?: string | null; po_id?: string; po_number?: string;
};
/** Where a part on the job is (services/part_states): what it still waits for, where that comes from,
 *  and what nothing answers for yet. */
export type PartState = { missing: number; /** With the job, off an order placed for it. */ arrived?: boolean; /** No quantity is kept for the product, so there is nothing to wait for. */ untracked?: boolean; from?: PartFrom[]; short?: number };
export type PartTone = "good" | "warn" | "plain";

/** The states of the job's parts by line, read again whenever the lines are. */
export function usePartStates(orderId: string, lines: Line[] | undefined, on: boolean): Record<string, PartState> {
  const [states, setStates] = useState<Record<string, PartState>>({});
  const any = on && !!lines?.some((l) => l.kind === "product");
  useEffect(() => {
    if (!any) { setStates({}); return; }
    let live = true;
    api.get<{ items?: Record<string, PartState> }>(`/orders/${orderId}/part-states`)
      .then((r) => { if (live) setStates(r.items || {}); })
      .catch(() => { if (live) setStates({}); });      // silent: a line without its state is still right
    return () => { live = false; };
  }, [orderId, lines, any]);
  return states;
}

// The year only when the date is far enough away to be mistaken for another year's.
const dayText = (d: Date, today: Date) => d.toLocaleDateString(shopLocale(), { month: "short", day: "numeric", ...(Math.abs(d.getTime() - today.getTime()) < 180 * 86400_000 ? {} : { year: "numeric" }) });

/** When the ordered units come: "ordered, due 2 Jan"; the first day when they come on several. */
function orderedWords(rows: PartFrom[]): { text: string; late: boolean } {
  const days = rows.map((r) => dayDate(r.expected_at)).filter((d): d is Date => !!d).sort((a, b) => a.getTime() - b.getTime());
  if (!days.length) return { text: "ordered, no date yet", late: false };
  const today = shopTodayDate(), first = days[0];
  const several = days.length < rows.length || new Set(days.map((d) => d.toDateString())).size > 1;
  const late = new Date(first).setHours(0, 0, 0, 0) < today.getTime();
  return { late, text: `ordered, ${several ? "first " : ""}${late ? "was " : ""}due ${dayText(first, today)}` };
}

/** What to say about a part, and how it reads. When its units come from several places, or only some
 *  are missing, each amount is said: "1 of 3 ordered, due 2 Jan. 2 not in stock". */
export function partWords(s: PartState, qty: number, closed: boolean): { text: string; tone: PartTone } {
  if (s.untracked) return { tone: "plain", text: "Not tracked in stock" };
  if (!s.missing) return { tone: "good", text: closed ? "Taken from stock" : s.arrived ? "Part arrived, kept for this job" : "In stock, kept for this job" };
  const rows = s.from || [], of = (state: PartFrom["state"]) => rows.filter((r) => r.state === state);
  const sum = (state: PartFrom["state"]) => of(state).reduce((n, r) => n + r.qty, 0);
  const ordered = orderedWords(of("ordered")), short = s.short || 0;
  // [how many, the words after an amount, the words when it is all of them]
  const all: [number, string, string?][] = [
    [sum("arrived"), "arrived", "Part arrived"],
    [sum("held"), "in stock, held for this job"],
    [sum("ordered"), ordered.text],
    [sum("draft"), "in an order not sent yet", "Order not sent yet"],
    [sum("shelf"), "in stock, not taken yet"],
    [short, "not in stock"],
  ];
  const said = all.filter(([n]) => n > 0);
  const num = (n: number) => +n.toFixed(3);
  const text = said.length === 1 && said[0][0] >= qty
    ? said[0][2] || said[0][1][0].toUpperCase() + said[0][1].slice(1)
    : said.map(([n, words], i) => `${num(n)}${i ? "\u00a0" : ` of ${num(qty)} `}${words}`).join(". ");      // a count never ends a line apart from its word
  const tone = short > 0 || sum("draft") > 0 || (sum("ordered") > 0 && ordered.late) ? "warn"
    : sum("ordered") > 0 || sum("shelf") > 0 ? "plain" : "good";      // green only when all of it is here for the job
  return { text, tone };
}
