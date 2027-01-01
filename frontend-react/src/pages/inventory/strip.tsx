// The line of numbers over Stock and Purchase orders: what is running out, what is on its way, what
// the stock is worth. Each one opens the list it counts, and the server counts both the same way.
import { useEffect, useState } from "react";
import { api } from "../../api/client";
import { STRIP, Stat } from "../timesheets/parts";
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

const ON = "shadow-[inset_0_-2px_0_rgb(var(--c-primary-text))]";
const n = (v?: number | null) => (v == null ? "—" : v.toLocaleString());
const some = (v: number | undefined, one: string, many = one) => (v ? `${v.toLocaleString()} ${v === 1 ? one : many}` : undefined);
const GRID = ["", "grid-cols-1", "grid-cols-2", "grid-cols-3"];

export function StockStrip({ sum, failed, view, orders, worth, onLow, onOrders, onWorth }: {
  sum: Summary | null; failed: boolean; view: "low" | "worth" | null; orders: boolean; worth: boolean;
  onLow: () => void; onOrders: () => void; onWorth: () => void;
}) {
  const late = failed ? "Didn't load" : undefined;
  return (
    <div className={`${STRIP} ${GRID[1 + (orders ? 1 : 0) + (worth ? 1 : 0)]}`} role="group" aria-label="Stock at a glance">
      <Stat label="Running out" value={n(sum?.low)} bad={!!sum?.out} note={late || some(sum?.out, "out of stock")} onClick={onLow} className={view === "low" ? ON : ""} />
      {orders && <Stat label="On its way" value={n(sum?.orders?.open)} note={late || some(sum?.orders?.late, "late")} onClick={onOrders} />}
      {worth && <Stat label="Stock worth" value={sum?.worth ? money(sum.worth.value) : "—"} note={late || some(sum?.worth?.products, "product", "products")} onClick={onWorth} className={view === "worth" ? ON : ""} />}
    </div>
  );
}

export function OrderStrip({ sum, failed, view, onPick }: { sum: Summary | null; failed: boolean; view: PoView | ""; onPick: (v: PoView) => void }) {
  const o = sum?.orders, late = failed ? "Didn't load" : undefined;
  return (
    <div className={`${STRIP} grid-cols-3`} role="group" aria-label="Purchase orders at a glance">
      <Stat label="On its way" value={n(o?.open)} note={late} onClick={() => onPick("open")} className={view === "open" ? ON : ""} />
      <Stat label="Late" value={n(o?.late)} bad={!!o?.late} note={late} onClick={() => onPick("late")} className={view === "late" ? ON : ""} />
      <Stat label="Drafts" value={n(o?.draft)} note={late} onClick={() => onPick("draft")} className={view === "draft" ? ON : ""} />
    </div>
  );
}
