// The line of numbers over Stock and Purchase orders: what is running out, what is on its way, what
// the stock is worth, or the figures a person chose (Customize). Each one opens the list it counts, and
// the server counts both the same way.
import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { Eye, EyeOff, SlidersHorizontal } from "lucide-react";
import { api } from "../../api/client";
import { IconButton } from "../../components/Button";
import { useMedia } from "../../hooks/useMedia";
import { keepBar, keptBar, labelOf, type Bar, type FigureId, type Side } from "./bar";
import { STRIP } from "../timesheets/parts";
import { money } from "./types";

export type Summary = {
  low: number | null; out: number | null;           // null = not in this person's bar, like the others
  orders: { open: number; late: number; draft: number } | null;
  worth: { value: number; products: number } | null;
  idle?: { value: number | null; products: number } | null;
  held?: number | null;
  bar?: Bar;
  own_places?: boolean;          // only the locations this person works with, while the full list shows every branch
};
export type PoView = "open" | "late" | "draft";

/** The figures, fetched again each time `refresh` changes, and the bar they belong in: until the server
 *  answers (or when it can't), the one this person had here last. */
export function useSummary(refresh: number, on: boolean, who?: string | null) {
  const [sum, setSum] = useState<Summary | null>(null);
  const [failed, setFailed] = useState(false);
  const last = useRef(0);      // only the newest answer counts
  const load = useCallback(async () => {
    const mine = ++last.current;
    try {
      const r = await api.get<Summary>("/inventory/summary");
      if (mine !== last.current) return;
      if (r.bar) keepBar(who, r.bar);
      setSum(r); setFailed(false);
    } catch { if (mine === last.current) { setSum(null); setFailed(true); } }
  }, [who]);
  useEffect(() => { if (on) load(); return () => { last.current++; }; }, [refresh, on, load]);
  return { sum, failed, reload: load, bar: sum ? sum.bar || null : keptBar(who) };
}

const n = (v?: number | null) => (v == null ? "—" : v.toLocaleString());
const some = (v: number | null | undefined, one: string, many = one) => (v ? `${v.toLocaleString()} ${v === 1 ? one : many}` : undefined);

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

const COVERED = "••••";

/** The eye beside a figure's name covers its amount. It lies over the figure: a button can't
 *  sit in a button. On a phone it keeps to the corner, so a tap on the middle still opens the list. */
function Cover({ label, covered, onCover, children }: { label: string; covered: boolean; onCover: (v: boolean) => void; children: ReactNode }) {
  const word = covered ? "Show the amount" : "Cover the amount", Icon = covered ? EyeOff : Eye;
  return (
    <div className="relative grid min-w-0">
      {children}
      <span className="pointer-events-none absolute left-0 top-0 flex max-w-full items-center pl-4 pt-3 max-sm:w-full max-sm:pl-3 max-sm:pr-1">
        <span aria-hidden className="invisible truncate text-label font-medium">{label}</span>
        <button type="button" aria-label={word} title={word} aria-pressed={covered} onClick={() => onCover(!covered)}
          className="hit44 pointer-events-auto -my-1 ml-0.5 max-sm:ml-auto grid h-6 w-6 shrink-0 place-items-center rounded text-ink-tertiary hover:text-ink-primary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/40"><Icon className="h-3.5 w-3.5" /></button>
      </span>
    </div>
  );
}

// "On its way" is the middle third over both lists, so switching between them never moves it: with
// nothing to its right it takes that third too.
export function StockStrip({ sum, failed, view, figures, covered, onSide, onOrders, onCover, onCustomize }: {
  sum: Summary | null; failed: boolean; view: Side | null; figures: FigureId[]; covered: boolean;
  onSide: (v: Side) => void; onOrders: (v: PoView) => void; onCover: (v: boolean) => void; onCustomize?: () => void;
}) {
  const phone = useMedia("(max-width: 639.98px)");
  if (!figures.length) return null;
  const err = failed ? "Didn't load" : undefined, wide = figures.length === 2 && figures[1] === "open";
  const amount = (v?: number | null) => (v == null ? undefined : covered ? COVERED : money(v));
  const side = (id: Side) => ({ label: labelOf(id, phone), on: view === id, onClick: () => onSide(id) });
  const order = (id: "open" | "late") => ({ label: labelOf(id), value: n(sum?.orders?.[id]), onClick: () => onOrders(id) });
  // One eye is enough: it covers every amount in the bar.
  const eyeOn = figures.includes("worth") ? "worth" : sum?.idle?.value != null ? "idle" : null;
  const figure: Record<FigureId, () => ReactNode> = {
    low: () => <Figure key="low" {...side("low")} value={n(sum?.low)} bad={!!sum?.out} note={err || some(sum?.out, "out of stock")} />,
    open: () => <Figure key="open" {...order("open")} note={err || some(sum?.orders?.late, "late")} wide={wide} />,
    late: () => <Figure key="late" {...order("late")} bad={!!sum?.orders?.late} note={err} />,
    worth: () => <Figure key="worth" {...side("worth")} value={amount(sum?.worth?.value) || "—"} note={err || some(sum?.worth?.products, "product", "products")} />,
    idle: () => <Figure key="idle" {...side("idle")} value={n(sum?.idle?.products)} note={err || (sum?.idle?.products ? amount(sum.idle.value) : undefined)} />,
    held: () => <Figure key="held" {...side("held")} value={n(sum?.held)} note={err} />,
  };
  return (
    <div className="relative">
      <div className={`${STRIP} ${figures.length === 3 || wide ? "grid-cols-3" : figures.length === 2 ? "grid-cols-2" : "grid-cols-1"}`} role="group" aria-label="Stock at a glance">
        {figures.map((id) => (id === eyeOn ? <Cover key={id} label={labelOf(id, phone)} covered={covered} onCover={onCover}>{figure[id]()}</Cover> : figure[id]()))}
      </div>
      {/* On a phone the figures need the width: there Customize is under the bookmark button only. */}
      {onCustomize && <IconButton label="Customize the bar" size="sm" onClick={onCustomize} icon={<SlidersHorizontal className="h-4 w-4" />} className="!absolute right-1.5 top-1.5 max-sm:hidden" />}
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
