import { useEffect, useState } from "react";
import { api } from "../../../api/client";
import { dayDate } from "../../../lib/serverTime";
import { shopLocale, shopTodayDate } from "../../../lib/shopTime";
import type { Line } from "./line";

/** Where a part on the job is (services/part_states). The order's number is only sent to people who work with orders. */
export type PartState = {
  state: "taken" | "arrived" | "held" | "ordered" | "draft" | "shelf" | "out"; missing: number; arrived?: boolean;
  expected_at?: string | null; po_id?: string; po_number?: string;
};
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

/** What to say about a part, and how it reads. Part of a line's quantity is said as such. */
export function partWords(s: PartState, qty: number, closed: boolean): { text: string; tone: PartTone } {
  if (s.state === "taken") return { tone: "good", text: closed ? "Taken from stock" : s.arrived ? "Part arrived, kept for this job" : "In stock, kept for this job" };
  const some = s.missing < qty ? `${+s.missing.toFixed(3)} of ${+qty.toFixed(3)} ` : "";
  const say = (t: string) => (some ? some + t[0].toLowerCase() + t.slice(1) : t);
  if (s.state === "arrived") return { tone: "good", text: some ? `${some}arrived` : "Part arrived" };
  if (s.state === "held") return { tone: "good", text: say("In stock, held for this job") };
  if (s.state === "shelf") return { tone: "plain", text: say("In stock, not taken yet") };
  if (s.state === "draft") return { tone: "warn", text: some ? `Order for ${some.trim()} not sent yet` : "Order not sent yet" };
  if (s.state === "out") return { tone: "warn", text: say("Not in stock") };
  const due = dayDate(s.expected_at);
  if (!due) return { tone: "plain", text: say("Ordered, no date yet") };
  const today = shopTodayDate();
  const late = due.setHours(0, 0, 0, 0) < today.getTime();
  return { tone: late ? "warn" : "plain", text: say(`Ordered, ${late ? "was due" : "due"} ${dayText(due, today)}`) };
}
