// The line of numbers over Stock and Purchase orders: what is running out, what is on its way, what
// the stock is worth. Each one opens the list it counts, and the server counts both the same way.
import { useEffect, useState } from "react";
import { api } from "../../api/client";
import { STRIP } from "../timesheets/parts";
import { money } from "./types";

export type Summary = {
  low: number; out: number;
  orders: { open: number; late: number; draft: number } | null;
  worth: { value: number; products: number } | null;
  own_places?: boolean;          // only the locations this person works with, while the full list shows every branch
};
export type PoView = "open" | "late" | "draft";

/** The figures, fetched again each time `refresh` changes. */
export function useSummary(refresh: number, on: boolean) {
  const [sum, setSum] = useState<Summary | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    if (!on) return;
    let live = true;
    api.get<Summary>("/inventory/summary")
      .then((r) => { if (live) { setSum(r); setFailed(false); } })
      .catch(() => { if (live) { setSum(null); setFailed(true); } });
    return () => { live = false; };
  }, [refresh, on]);
  return { sum, failed };
}

const n = (v?: number | null) => (v == null ? "—" : v.toLocaleString());
const some = (v: number | undefined, one: string, many = one) => (v ? `${v.toLocaleString()} ${v === 1 ? one : many}` : undefined);

/** One number. Chosen, it looks as over Invoices and Recent sales: a blue line on top, a light blue tint. */
function Figure({ label, value, note, bad, on, wide, onClick }: { label: string; value: string; note?: string; bad?: boolean; /** this number is the list's filter; undefined = it opens another tab */ on?: boolean; /** takes the last third too */ wide?: boolean; onClick: () => void }) {
  return (
    <button type="button" aria-pressed={on} onClick={onClick} title={on ? "Click again to show all" : undefined}
      className={`flex min-w-0 flex-col items-stretch justify-start px-4 pb-3.5 pt-3 text-left transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-primary/40 max-sm:px-3 ${wide ? "col-span-2" : ""} ${on ? "bg-blue-50 shadow-[inset_0_2px_0_rgb(var(--c-primary-text))]" : "bg-white hover:bg-slate-50"}`}>
      <span className={`block truncate text-label ${on ? "font-medium text-primary" : "text-ink-tertiary"}`}>{label}</span>
      <span className="mt-0.5 flex flex-wrap items-baseline justify-between gap-x-3">
        <span className={`whitespace-nowrap text-lg font-semibold tabular-nums ${bad ? "text-rose-600" : "text-ink-primary"}`}>{value}</span>
        {note && <span className="text-xs text-ink-tertiary">{note}</span>}
      </span>
    </button>
  );
}

// "On its way" is the middle third over both lists, so switching between them never moves it.
export function StockStrip({ sum, failed, view, orders, worth, onLow, onOrders, onWorth }: {
  sum: Summary | null; failed: boolean; view: "low" | "worth" | null; orders: boolean; worth: boolean;
  onLow: () => void; onOrders: () => void; onWorth: () => void;
}) {
  const late = failed ? "Didn't load" : undefined;
  return (
    <div className={`${STRIP} ${orders ? "grid-cols-3" : worth ? "grid-cols-2" : "grid-cols-1"}`} role="group" aria-label="Stock at a glance">
      <Figure label="Running out" value={n(sum?.low)} bad={!!sum?.out} note={late || some(sum?.out, "out of stock")} onClick={onLow} on={view === "low"} />
      {orders && <Figure label="On its way" value={n(sum?.orders?.open)} note={late || some(sum?.orders?.late, "late")} onClick={onOrders} wide={!worth} />}
      {worth && <Figure label="Stock worth" value={sum?.worth ? money(sum.worth.value) : "—"} note={late || some(sum?.worth?.products, "product", "products")} onClick={onWorth} on={view === "worth"} />}
    </div>
  );
}

export function OrderStrip({ sum, failed, view, onPick }: { sum: Summary | null; failed: boolean; view: PoView | ""; onPick: (v: PoView) => void }) {
  const o = sum?.orders, late = failed ? "Didn't load" : undefined;
  return (
    <div className={`${STRIP} grid-cols-3`} role="group" aria-label="Purchase orders at a glance">
      <Figure label="Late" value={n(o?.late)} bad={!!o?.late} note={late} onClick={() => onPick("late")} on={view === "late"} />
      <Figure label="On its way" value={n(o?.open)} note={late} onClick={() => onPick("open")} on={view === "open"} />
      <Figure label="Drafts" value={n(o?.draft)} note={late} onClick={() => onPick("draft")} on={view === "draft"} />
    </div>
  );
}
