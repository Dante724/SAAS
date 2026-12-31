import { useCallback, useEffect, useState } from "react";
import { api } from "../api/client";
import { loadFailed } from "../lib/notice";
import { heldAt, type Bin, type BinStockRow, type HeldBin } from "../lib/stockBins";

/** The shop's "Shelf and bin locations" setting: off (or not loaded yet) hides every bin field. */
export function useBinsEnabled(): boolean {
  const [on, setOn] = useState(false);
  useEffect(() => {
    let live = true;
    (async () => {
      try { const r = await api.get<{ enable_bins?: boolean }>("/staff/inventory-settings"); if (live) setOn(!!r?.enable_bins); }
      catch { /* silent: without the setting the bin fields stay hidden and the server picks */ }
    })();
    return () => { live = false; };
  }, []);
  return on;
}

/** The shop's "Cross-reference search" setting: on (the default) lets a product be found by the
 *  other part numbers it answers to. Off (or not loaded yet) hides the cross-reference field. */
export function useCrossRefsEnabled(): boolean {
  const [on, setOn] = useState(true);
  useEffect(() => {
    let live = true;
    (async () => {
      try { const r = await api.get<{ enable_cross_refs?: boolean }>("/staff/inventory-settings"); if (live) setOn(r?.enable_cross_refs !== false); }
      catch { /* silent: the field just stays as it loaded */ }
    })();
    return () => { live = false; };
  }, []);
  return on;
}

/** The bins of a location (or one of its warehouses). Empty while loading, or when `on` is false. */
export function useLocationBins(locationId: string | null | undefined, on: boolean, warehouseId?: string | null): Bin[] {
  const [bins, setBins] = useState<Bin[]>([]);
  useEffect(() => {
    if (!on || !locationId) { setBins([]); return; }
    let live = true;
    api.get<{ items: Bin[] }>(`/bins?location_id=${encodeURIComponent(locationId)}`)
      .then((r) => { if (live) setBins((r.items || []).filter((b) => !warehouseId || !b.warehouse_id || b.warehouse_id === warehouseId)); })
      .catch((e) => { if (live) { setBins([]); loadFailed("bins")(e); } });
    return () => { live = false; };
  }, [locationId, on, warehouseId]);
  return bins;
}

/** Where a product is at a location. `held` is null while loading. With a warehouse: its own bins, and
 *  the stock in no bin that is its own (or nobody's), as stock documents draw it. */
export function useHeldBins(partId: string, locationId: string | null | undefined, warehouseId?: string, reload = 0): { held: HeldBin[] | null; failed: boolean; retry: () => void } {
  const [held, setHeld] = useState<HeldBin[] | null>(null);
  const [failed, setFailed] = useState(false);
  const [n, setN] = useState(0);
  useEffect(() => {
    setHeld(null); setFailed(false);
    if (!partId || !locationId) return;
    let live = true;
    api.get<{ items: BinStockRow[] }>(`/inventory/parts/${partId}/stock`)
      .then((r) => {
        const rows = r.items || [];
        const own = rows.some((x) => !x.bin_id && x.warehouse_id === warehouseId && x.available > 0) ? warehouseId : null;
        const ours = (x: BinStockRow) => (x.bin_id ? !x.bin_warehouse_id || x.bin_warehouse_id === warehouseId : (x.warehouse_id || null) === own);
        if (live) setHeld(heldAt(warehouseId ? rows.filter(ours) : rows, locationId));
      })
      .catch(() => { if (live) setFailed(true); });
    return () => { live = false; };
  }, [partId, locationId, warehouseId, n, reload]);
  return { held, failed, retry: useCallback(() => setN((x) => x + 1), []) };
}
