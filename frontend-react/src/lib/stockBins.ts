// ii144c — per-bin stock on the client: the product card and the job's "take from" choice read the
// rows /inventory/parts/{id}/stock returns (one per bin, plus each location's unbinned stock).

export type BinStockRow = {
  location: string; location_id?: string; bin_id?: string | null; bin?: string | null; warehouse_id?: string | null;
  available: number; reserved?: number; value?: number | null;
};

/** "Main shop · A1", or just the location for unbinned stock. */
export function rowLabel(r: BinStockRow): string {
  return r.bin ? `${r.location} · ${r.bin}` : r.location;
}

type LocationTotal = { location: string; location_id?: string; available: number; reserved: number; value: number | null };

/** One total per location (the bins added together), in first-seen order. */
export function byLocation(rows: BinStockRow[]): LocationTotal[] {
  const out: LocationTotal[] = [];
  for (const r of rows) {
    const hit = out.find((o) => (o.location_id && o.location_id === r.location_id) || (!o.location_id && o.location === r.location));
    if (hit) {
      hit.available += r.available || 0; hit.reserved += r.reserved || 0;
      hit.value = hit.value == null || r.value == null ? null : hit.value + r.value;
    } else out.push({ location: r.location, location_id: r.location_id, available: r.available || 0, reserved: r.reserved || 0, value: r.value ?? null });
  }
  return out;
}

/** A place at one location that holds a product: a bin, or (bin_id null) stock that is in no bin. */
export type HeldBin = { bin_id: string | null; bin?: string | null; location_id?: string; available: number };
/** What a line takes from one place. The server takes exactly these. */
export type BinPick = { bin_id: string | null; qty: number };
export type Bin = { id: string; name: string; location_id?: string; warehouse_id?: string | null; is_default?: boolean };

const num = (n: number) => String(Math.round(n * 10000) / 10000);
export const pickedQty = (picks: BinPick[] = []) => Math.round(picks.reduce((n, p) => n + p.qty, 0) * 10000) / 10000;
export const placeName = (h?: { bin_id: string | null; bin?: string | null }) => (h?.bin_id ? h.bin || "bin" : "Not in a bin");

/** Where the product is at a location, in the order the server draws it when nobody chooses:
 *  stock in no bin first, then the fullest bin. */
export function heldAt(rows: (HeldBin | BinStockRow)[], locationId?: string | null): HeldBin[] {
  const at = new Map<string, HeldBin>();
  for (const r of rows) {
    if (!((r.available || 0) > 0) || (locationId && r.location_id !== locationId)) continue;
    const key = r.bin_id || "";
    const hit = at.get(key);
    if (hit) hit.available += r.available;
    else at.set(key, { bin_id: r.bin_id || null, bin: r.bin, location_id: r.location_id, available: r.available });
  }
  return [...at.values()].sort((a, b) => Number(!!a.bin_id) - Number(!!b.bin_id) || b.available - a.available);
}

/** The picks for `qty`, keeping what the person already chose: more is added to the bins in use first,
 *  less is taken off the last ones. What the location can't cover stays unpicked. */
export function fitPicks(prev: BinPick[] | undefined, held: HeldBin[], qty: number): BinPick[] {
  const want = new Map((prev || []).filter((p) => held.some((h) => h.bin_id === p.bin_id)).map((p) => [p.bin_id, p.qty]));
  let left = qty - pickedQty([...want].map(([bin_id, q]) => ({ bin_id, qty: q })));
  const inUse = held.filter((h) => want.has(h.bin_id)), rest = held.filter((h) => !want.has(h.bin_id));
  if (left > 0) for (const h of [...inUse, ...rest]) {
    const add = Math.min(left, Math.max(0, h.available - (want.get(h.bin_id) || 0)));
    if (add > 0) { want.set(h.bin_id, (want.get(h.bin_id) || 0) + add); left -= add; }
  }
  else for (const h of [...inUse].reverse()) {
    const off = Math.min(-left, want.get(h.bin_id) || 0);
    want.set(h.bin_id, (want.get(h.bin_id) || 0) - off); left += off;
  }
  return held.filter((h) => (want.get(h.bin_id) || 0) > 1e-9).map((h) => ({ bin_id: h.bin_id, qty: want.get(h.bin_id)! }));
}

/** Why these picks can't be saved, or null. A short bin says so; nothing is taken from another one. */
export function pickProblem(held: HeldBin[], picks: BinPick[] | undefined, qty: number): string | null {
  for (const p of picks || []) {
    const h = held.find((x) => x.bin_id === p.bin_id);
    if (p.qty > 0 && !h) return p.bin_id ? "The bin you chose is empty now." : "Nothing is left outside a bin.";
    if (p.qty > (h?.available || 0) + 1e-9) return `Only ${num(h?.available || 0)} ${p.bin_id ? `in ${placeName(h)}` : "outside a bin"}, not ${num(p.qty)}.`;
  }
  const missing = qty - pickedQty(picks);
  if (missing <= 1e-9) return null;
  const all = held.reduce((n, h) => n + h.available, 0);
  return all + 1e-9 < qty ? `Only ${num(all)} in stock here, not ${num(qty)}.` : `Choose the bin for ${num(missing)} more.`;
}

/** When the picks are short: what is really in those bins, and the rest from the others. Null when the
 *  location hasn't enough. */
export function otherBins(held: HeldBin[], picks: BinPick[] | undefined, qty: number): { picks: BinPick[]; label: string } | null {
  if (held.reduce((n, h) => n + h.available, 0) + 1e-9 < qty) return null;
  const had = (picks || []).map((p) => ({ ...p, qty: Math.min(p.qty, held.find((h) => h.bin_id === p.bin_id)?.available || 0) })).filter((p) => p.qty > 0);
  const next = fitPicks(had, held, qty);
  const more = next.map((p) => ({ ...p, qty: p.qty - (had.find((x) => x.bin_id === p.bin_id)?.qty || 0) })).filter((p) => p.qty > 1e-9);
  if (!more.length) return null;
  const place = (p: BinPick) => (p.bin_id ? `from ${placeName(held.find((h) => h.bin_id === p.bin_id))}` : "from outside a bin");
  return { picks: next, label: more.map((p) => `${num(p.qty)} ${place(p)}`).join(" and ") };
}

/** "Shelf 1", or "Shelf 1 (2), Shelf 2 (1)" when a line takes from more than one place. */
export function picksLabel(held: HeldBin[], picks: BinPick[] = []): string {
  const name = (p: BinPick) => placeName(held.find((h) => h.bin_id === p.bin_id) || p);
  return picks.length === 1 ? name(picks[0]) : picks.map((p) => `${name(p)} (${num(p.qty)})`).join(", ");
}
