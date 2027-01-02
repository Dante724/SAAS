// What is for sale: groups as a row of chips, and the items as tiles or as a list.
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { api } from "../../api/client";
import TeklySelect from "../../components/TeklySelect";
import ProductPicture from "../../components/ProductPicture";
import { tintOf } from "../../lib/productSymbol";
import type { FlatCategory } from "../../hooks/useCategories";
import { cash, qtyText, stockChip, type Item } from "./types";

export type View = "tiles" | "list";
/** Tiles: the group's color fills the field behind the symbol, or ("white") only the symbol has it. */
export const TILES: "field" | "white" = import.meta.env.VITE_COUNTER_TILES === "white" ? "white" : "field";

const CHIP = "hit44 inline-flex h-[30px] shrink-0 items-center gap-1.5 whitespace-nowrap rounded-full px-3 text-label font-medium transition-colors max-sm:h-9";
/** One row of groups; the ones that don't fit are in "More groups", with the groups inside groups. */
export function Groups({ cats, work, value, services, onPick }: { cats: FlatCategory[]; /** The groups of services: in "More groups" only. */ work: FlatCategory[]; value: string; services: boolean; onPick: (v: string) => void }) {
  const row = useRef<HTMLDivElement>(null), [cut, setCut] = useState(false);
  const top = cats.filter((c) => c.depth === 0), indent = (c: FlatCategory) => `${"\u00a0\u00a0".repeat(c.depth)}${c.name}`;
  const more = [...cats.map((c) => ({ id: c.id, label: indent(c) })), ...work.map((c) => ({ id: c.id, label: `Services: ${c.name}` }))], nested = more.length > top.length;
  const names = top.map((c) => c.name).join("|");
  useLayoutEffect(() => {
    const el = row.current;
    if (!el) return;
    const look = () => setCut(el.scrollHeight > el.clientHeight + 4);
    look();
    const ro = typeof ResizeObserver !== "undefined" ? new ResizeObserver(look) : null;
    ro?.observe(el);
    return () => ro?.disconnect();
  }, [names, services]);
  if (!top.length && !services) return null;
  const chip = (id: string, label: string, tint?: string) => (
    <button key={id || "all"} type="button" aria-pressed={value === id} onClick={() => onPick(value === id ? "" : id)}
      className={`${CHIP} ${value === id ? "bg-primary/10 text-primary shadow-[inset_0_0_0_1px_rgb(var(--c-primary-text))]" : "bg-white text-ink-secondary shadow-[inset_0_0_0_1px_rgb(var(--c-hairline))] hover:text-ink-primary"}`}>
      {tint && <span aria-hidden className={`h-2 w-2 rounded-full tint-${tint} bg-[rgb(var(--tint-line))]`} />}{label}</button>);
  return (
    <div className="flex items-start gap-2">
      <div ref={row} role="group" aria-label="Groups" className="flex h-[30px] min-w-0 flex-1 flex-wrap gap-x-2 gap-y-6 overflow-hidden max-sm:-mx-4 max-sm:h-9 max-sm:flex-nowrap max-sm:overflow-x-auto max-sm:px-4 max-sm:[scrollbar-width:none]">
        {chip("", "All")}{services && chip("service", "Services")}{top.map((c) => chip(c.id, c.name, tintOf({ category: c.name })))}
      </div>
      {(cut || more.length > top.length) && <div className={`form-sheet -my-0.5 w-36 shrink-0 ${nested ? "" : "max-sm:hidden"}`}><TeklySelect aria-label="More groups" value={more.some((c) => c.id === value) ? value : ""} onChange={(e) => onPick(e.target.value)} className="glass-input w-full">
        <option value="">More groups</option>{more.map((c) => <option key={c.id} value={c.id}>{c.label}</option>)}
      </TeklySelect></div>}
    </div>
  );
}

const TILE_GRID = "grid grid-cols-[repeat(auto-fill,minmax(144px,1fr))] gap-3";
const LIST_GRID = "grid grid-cols-1 gap-px bg-[rgb(var(--c-hairline))] sm:grid-cols-2 min-[1700px]:grid-cols-3";
const FOCUS = "focus-visible:z-10 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/40";

// Photos in the size of a tile, by the small one of the list that they stand for.
const sharp = new Map<string, string>();
/** The list brings small photos, quickly; the tiles' sharper ones follow in one request. */
function useSharpPhotos(rows: Item[] | null, tiles: boolean) {
  const [, drawn] = useState(0);
  useEffect(() => {
    const need = tiles ? (rows || []).filter((r) => r.kind !== "service" && r.image_data && !sharp.has(r.image_data)) : [];
    if (!need.length) return;
    let here = true;
    api.get<{ photos: Record<string, string> }>(`/sales/items/photos?ids=${need.map((r) => r.id).join(",")}`).then((got) => {
      if (sharp.size > 200) sharp.clear();
      for (const r of need) { const p = got?.photos?.[r.id]; if (p) sharp.set(r.image_data!, p); }
      if (here) drawn((n) => n + 1);
    }, () => undefined);                               // the small ones stay
    return () => { here = false; };
  }, [rows, tiles]);
  return (it: Item) => (it.image_data ? sharp.get(it.image_data) : undefined);
}

export default function Items({ rows, view, count, place, onAdd }: {
  /** null = still loading. */ rows: Item[] | null; view: View; count: (it: Item) => number; place: string; onAdd: (it: Item) => void;
}) {
  const tiles = view === "tiles", photo = useSharpPhotos(rows, tiles);
  if (!rows) return tiles
    ? <div className={TILE_GRID}>{Array.from({ length: 10 }, (_, i) => <div key={i} className="h-[190px] animate-pulse rounded-lg bg-white shadow-control"><div className="h-[84px] rounded-t-lg bg-slate-100" /></div>)}</div>
    : <div className={LIST_GRID}>{Array.from({ length: 8 }, (_, i) => <div key={i} className="h-[60px] bg-white p-4"><div className="h-3 w-2/3 animate-pulse rounded bg-slate-100" /></div>)}</div>;
  return (
    <div className={tiles ? TILE_GRID : LIST_GRID}>
      {rows.map((it) => {
        const service = it.kind === "service", chip = service ? null : stockChip(it.qty_available, it.low_stock, it.track_inventory !== false);
        const n = count(it), gone = !service && it.track_inventory !== false && (it.qty_available || 0) <= 0;
        const stock = service ? "Service" : <span data-testid="stock-chip" data-warn={chip!.warn ? "true" : "false"} className={`tabular-nums ${chip!.warn ? "text-amber-800" : ""}`}>{chip!.label}</span>;
        const ink = gone ? "text-ink-tertiary" : "text-ink-primary";
        const act = { type: "button" as const, disabled: gone, onClick: () => onAdd(it), title: gone ? `Out of stock${place ? ` at ${place}` : ""}` : undefined };
        // the box around the button feels the cursor: a greyed button doesn't
        return tiles ? (
          <div key={it.id} data-item={it.id} className="grid select-none [-webkit-touch-callout:none]">
            <button {...act} className={`relative flex flex-col overflow-hidden rounded-lg bg-white text-left transition-[transform,box-shadow] duration-150 disabled:cursor-not-allowed enabled:hover:-translate-y-px enabled:active:translate-y-0 ${FOCUS}
              ${n > 0 ? "shadow-[0_0_0_1px_rgb(var(--c-primary-text))]" : "shadow-[0_0_0_1px_rgb(var(--c-hairline))] enabled:hover:shadow-[0_0_0_1px_rgb(var(--c-primary-text))]"}`}>
              <span className="block h-[84px] w-full"><ProductPicture of={it} photo={photo(it)} size="fill" muted={gone} plain={TILES === "white"} /></span>
              {n > 0 && <span className="absolute right-1.5 top-1.5 grid h-[22px] min-w-[22px] place-items-center rounded-full bg-primary px-1.5 text-xs font-semibold tabular-nums text-white">{qtyText(n)}<span className="sr-only"> added</span></span>}
              <span className={`block w-full flex-1 px-3 pb-2.5 ${TILES === "white" ? "pt-1.5" : "pt-2.5"}`}>
                <span className={`line-clamp-2 h-10 text-sm font-medium leading-5 ${ink}`}>{it.name}</span>
                <span className={`mt-1 block text-sm font-semibold tabular-nums ${ink}`}>{cash(it.sell_price)}</span>
                <span className="block truncate text-xs text-ink-tertiary">{stock}</span>
              </span>
            </button>
          </div>
        ) : (
          <div key={it.id} data-item={it.id} className="grid min-w-0 select-none bg-white [-webkit-touch-callout:none]">
            <button {...act} className={`flex min-h-[60px] min-w-0 items-center gap-3 bg-white px-4 py-2 text-left transition-colors hover:bg-slate-50 active:bg-slate-100 disabled:cursor-not-allowed disabled:hover:bg-white focus-visible:ring-inset ${FOCUS}`}>
              <ProductPicture of={it} muted={gone} />
              <span className="min-w-0 flex-1">
                <span className={`block truncate text-sm font-medium ${ink}`}>{it.name}</span>
                <span className="block truncate text-xs text-ink-tertiary">{!service && it.sku && `${it.sku}, `}{stock}</span>
              </span>
              <span className="shrink-0 text-right"><span className={`block text-sm font-medium tabular-nums ${ink}`}>{cash(it.sell_price)}</span>
                {n > 0 && <span className="block text-xs font-medium tabular-nums text-primary">{qtyText(n)} added</span>}</span>
            </button>
          </div>);
      })}
      {!tiles && rows.length % 2 === 1 && <div aria-hidden className="hidden bg-white sm:block min-[1700px]:hidden" />}
      {!tiles && rows.length % 3 !== 0 && <div aria-hidden className={`hidden bg-white min-[1700px]:block ${rows.length % 3 === 1 ? "col-span-2" : ""}`} />}
    </div>
  );
}
