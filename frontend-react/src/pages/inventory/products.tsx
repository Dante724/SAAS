// Picking a product in an Inventory form. The shop may have tens of thousands, so a form loads the
// first few by name and asks the server for the rest as someone types.
import { useEffect, useRef, useState } from "react";
import TeklySelect from "../../components/TeklySelect";
import { api } from "../../api/client";
import { loadFailed } from "../../lib/notice";
import type { Product } from "./types";

const FEW = 50;
export type ProductPool = {
  /** The first few by name: what an empty search shows. */ first: Product[];
  /** They didn't load: an empty list isn't an empty shop. */ failed: boolean; retry: () => Promise<void>;
  get: (id: string) => Product | undefined;
  add: (items: Product[]) => void;
  find: (text: string) => Promise<Product[]>;
  /** The products with these ids, fetching the ones not seen yet. */ need: (ids: string[]) => Promise<Product[]>;
};

/** These products, whatever list they are in. */
export async function productsById(ids: string[]): Promise<Product[]> {
  const out: Product[] = [];
  for (let i = 0; i < ids.length; i += 100) {
    const r = await api.get<{ items: Product[] }>(`/catalog/products?limit=100&ids=${ids.slice(i, i + 100).join(",")}`);
    out.push(...(r.items || []));
  }
  return out;
}

/** What a form picks products from. `known`: ones the page has already. `stocked`: only those with a quantity. */
export function useProducts(known: Product[] = [], { stocked = false, on = true }: { stocked?: boolean; on?: boolean } = {}): ProductPool {
  const seen = useRef(new Map<string, Product>());
  known.forEach((p) => { if (!seen.current.has(p.id)) seen.current.set(p.id, p); });
  const [first, setFirst] = useState<Product[]>([]);
  const [failed, setFailed] = useState(false);
  const [, again] = useState(0);
  const keep = (items: Product[]) => items.forEach((p) => seen.current.set(p.id, p));
  const find = async (text: string) => {
    const r = await api.get<{ items: Product[] }>(`/catalog/products?limit=${FEW}${stocked ? "&tracked=true" : ""}${text ? `&search=${encodeURIComponent(text)}` : ""}`);
    const items = (r.items || []).filter((p) => !stocked || p.track_inventory !== false);
    keep(items);
    // a scanned or typed code that is exactly one product's comes before names that only contain it
    const code = text.trim().toLowerCase();
    const exact = (p: Product) => [p.sku, p.barcode, ...(p.extra_barcodes || [])].some((c) => c?.toLowerCase() === code);
    return code ? [...items.filter(exact), ...items.filter((p) => !exact(p))] : items;
  };
  const retry = async () => { setFirst(await find("")); setFailed(false); };
  useEffect(() => {
    if (!on) return;
    let live = true;
    find("").then((items) => { if (live) { setFirst(items); setFailed(false); } }).catch((e) => { if (live) { setFailed(true); loadFailed("products")(e); } });
    return () => { live = false; };
  }, [on, stocked]);   // eslint-disable-line react-hooks/exhaustive-deps
  return {
    first, failed, retry, find, get: (id) => seen.current.get(id),
    add: (items) => { keep(items); again((n) => n + 1); },
    need: async (ids) => {
      const missing = [...new Set(ids)].filter((id) => id && !seen.current.has(id));
      if (missing.length) keep(await productsById(missing));
      return ids.map((id) => seen.current.get(id)).filter((p): p is Product => !!p);
    },
  };
}

/** The product field of one line: a dropdown whose search box asks the server (name, SKU, barcode). */
export function ProductSelect({ pool, value, name, onPick, label, className }: {
  pool: ProductPool; value: string; /** what the line is called when its product isn't loaded */ name?: string;
  onPick: (id: string) => void; label: string; className?: string;
}) {
  const [q, setQ] = useState("");
  const [hits, setHits] = useState<Product[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);
  const asked = useRef(0);
  const search = (text: string) => {
    const mine = ++asked.current, t = text.trim();
    setQ(t); setFailed(false);
    if (!t) {
      setHits(null); setBusy(pool.failed);
      if (pool.failed) pool.retry().catch(() => { /* silent: pool.failed still says so */ }).finally(() => { if (mine === asked.current) setBusy(false); });
      return;
    }
    setBusy(true);
    setTimeout(() => {
      if (mine !== asked.current) return;
      pool.find(t).then((r) => { if (mine === asked.current) { setHits(r); setBusy(false); } })
        .catch(() => { if (mine === asked.current) { setHits([]); setFailed(true); setBusy(false); } });
    }, 200);
  };
  const shown = hits ?? pool.first;
  const mine = value && !shown.some((p) => p.id === value) ? pool.get(value) || { id: value, name: name || "Product" } : null;
  const text = (p: Product) => `${p.name}${p.sku ? ` (${p.sku})` : ""}`;
  return (
    <TeklySelect aria-label={label} value={value} onChange={(e) => onPick(e.target.value)} onSearch={search} searching={busy} searchFailed={failed || (!q && pool.failed)} searchHint="Name, SKU or barcode" className={className}>
      <option value="">Select product…</option>
      {mine && <option value={mine.id} hidden={!!q}>{text(mine)}</option>}
      {shown.map((p) => <option key={p.id} value={p.id}>{text(p)}</option>)}
    </TeklySelect>
  );
}
