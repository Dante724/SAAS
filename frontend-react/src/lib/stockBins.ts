// ii144c — per-bin stock on the client: the product card and the job's "take from" choice read the
// rows /inventory/parts/{id}/stock returns (one per bin, plus each location's unbinned stock).

export type BinStockRow = {
  location: string; location_id?: string; bin_id?: string | null; bin?: string | null; warehouse_id?: string | null;
  bin_warehouse_id?: string | null; whole?: boolean;
  available: number; reserved?: number; value?: number | null; take_order?: number;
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
export type HeldBin = { bin_id: string | null; bin?: string | null; location_id?: string; available: number;
  whole?: boolean };      // the product is counted in whole pieces
/** What a line takes from one place. `auto` marks what the screen filled in by itself: the server may take
 *  it elsewhere if that bin is short by then. Without it a person chose, and it is exactly these. */
export type BinPick = { bin_id: string | null; qty: number; auto?: boolean };
/** A save refused because a bin ran short (409) or was deleted (404): look at the shelves again. */
export const binsChanged = (e: any) => e?.status === 409 || e?.status === 404;
/** Did a person choose these bins? */
export const chosen = (picks: BinPick[] = []) => picks.some((p) => !p.auto);
export type Bin = { id: string; name: string; location_id?: string; warehouse_id?: string | null; is_default?: boolean };

const num = (n: number) => String(Math.round(n * 10000) / 10000);
export const pickedQty = (picks: BinPick[] = []) => Math.round(picks.reduce((n, p) => n + p.qty, 0) * 10000) / 10000;
export const placeName = (h?: { bin_id: string | null; bin?: string | null }) => (h?.bin_id ? h.bin || "bin" : "Not in a bin");

/** Where the product is at a location, in the order the server says it draws them when nobody chooses. */
export function heldAt(rows: (HeldBin | BinStockRow)[], locationId?: string | null): HeldBin[] {
  const at = new Map<string, HeldBin>();
  const turn = (r: HeldBin | BinStockRow) => ("take_order" in r && r.take_order) || 0;
  for (const r of [...rows].sort((a, b) => turn(a) - turn(b))) {
    if (!((r.available || 0) > 0) || (locationId && r.location_id !== locationId)) continue;
    const key = r.bin_id || "";
    const hit = at.get(key);
    if (hit) hit.available += r.available;
    else at.set(key, { bin_id: r.bin_id || null, bin: r.bin, location_id: r.location_id, available: r.available, ...(r.whole ? { whole: true } : {}) });
  }
  return [...at.values()];
}

/** The picks for `qty`, keeping what the person already chose: more is added to the bins in use first,
 *  less is taken off the last ones. What the location can't cover stays unpicked. Until a person has
 *  chosen, the result is marked `auto`. */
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
  return held.filter((h) => (want.get(h.bin_id) || 0) > 1e-9)
    .map((h) => ({ bin_id: h.bin_id, qty: want.get(h.bin_id)!, ...(chosen(prev) ? {} : { auto: true }) }));
}

/** The line's own quantity is part of a piece, for a product counted in whole ones. */
const halfPiece = (held: HeldBin[], qty: number) => (held.some((h) => h.whole) && qty % 1 > 1e-9 ? `Whole pieces only, not ${num(qty)}.` : null);

/** Why these picks can't be saved, or null. A short bin says so; nothing is taken from another one. */
export function pickProblem(held: HeldBin[], picks: BinPick[] | undefined, qty: number): string | null {
  const all = held.reduce((n, h) => n + h.available, 0);
  for (const p of picks || []) {
    const h = held.find((x) => x.bin_id === p.bin_id);
    if (h?.whole && p.qty % 1 > 1e-9) return `Whole pieces only, not ${num(p.qty)}.`;
    if (p.qty > 0 && !h && all > 0 && all + 1e-9 < qty) return `Only ${num(all)} in stock here, not ${num(qty)}.`;
    if (p.qty > 0 && !h) return p.bin_id ? "The bin you chose is empty now." : "Nothing is left outside a bin.";
    if (p.qty > (h?.available || 0) + 1e-9) return `Only ${num(h?.available || 0)} ${p.bin_id ? `in ${placeName(h)}` : "outside a bin"}, not ${num(p.qty)}.`;
  }
  const half = halfPiece(held, qty);
  if (half) return half;
  const missing = qty - pickedQty(picks);
  if (missing < -1e-9) return `That's ${num(-missing)} more than the ${num(qty)} on this line.`;
  if (missing <= 1e-9) return null;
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
  return { picks: next.map(({ bin_id, qty: n }) => ({ bin_id, qty: n })), label: more.map((p) => `${num(p.qty)} ${place(p)}`).join(" and ") };
}

/** What stops a form from saving: a problem with bins a person chose or emptied. Bins the screen filled
 *  in never do; the server takes the stock from where it is, or says there isn't enough. Half a whole
 *  piece always does. */
export function binsBlock(held: HeldBin[], picks: BinPick[] | undefined, qty: number): string | null {
  const untouched = picks?.length ? !chosen(picks) : !held.some((h) => h.available > 0);
  return untouched ? halfPiece(held, qty) : pickProblem(held, picks, qty);
}

/** What follows "From": "Shelf 1", or "Shelf 1 (2), outside a bin (1)" when a line takes from more than one place. */
export function picksLabel(held: HeldBin[], picks: BinPick[] = []): string {
  const name = (p: BinPick) => (p.bin_id ? "" : "outside a bin") || placeName(held.find((h) => h.bin_id === p.bin_id) || p);
  return picks.length === 1 ? name(picks[0]) : picks.map((p) => `${name(p)} (${num(p.qty)})`).join(", ");
}
