import { useEffect, useState } from "react";
import TeklySelect from "./TeklySelect";
import { M } from "./Shell";
import Dialog from "./Dialog";
import Button from "./Button";
import BinScanField from "./BinScanField";
import { api } from "../api/client";

type Bin = { id: string; name: string; location_id: string };

/**
 * ii144c — move some of a product from one bin to another at the same location (or put unbinned
 * stock away into a bin). The destination can be picked or scanned.
 */
export default function MoveStockDialog({ partId, partName, locationId, fromBinId, fromLabel, max, onClose, onMoved }: {
  partId: string; partName: string; locationId: string; fromBinId: string | null; fromLabel: string; max: number;
  onClose: () => void; onMoved: () => void;
}) {
  const [bins, setBins] = useState<Bin[]>([]);
  const [to, setTo] = useState("");
  const [qty, setQty] = useState(Math.min(1, max) || 1);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => {
    api.get<any>(`/bins?location_id=${encodeURIComponent(locationId)}`).then((r) => {
      const it = (r.items || []).filter((b: Bin) => b.id !== fromBinId && b.location_id === locationId);
      setBins(it); setTo((c) => c || it[0]?.id || "");
    }).catch(() => setBins([]));
  }, [locationId, fromBinId]);
  async function move() {
    if (!to) { setErr("Pick the bin to move it to."); return; }
    if (!(qty > 0) || qty > max) { setErr(`Move between 1 and ${max}.`); return; }
    setBusy(true); setErr(null);
    try {
      await api.post("/bins/transfer", { part_id: partId, source_bin_id: fromBinId, destination_bin_id: to, qty, location_id: locationId });
      onMoved();
    } catch (e: any) { setErr(e?.message || "Couldn't move the stock"); setBusy(false); }
  }
  const fld = "w-full bg-white border border-slate-200 rounded-lg text-sm px-2.5 py-2";
  return (
    <Dialog title={`Move ${partName}`} label="Move stock" onClose={onClose} size="sm"
      footer={<>
        <Button variant="primary" onClick={move} disabled={busy || !to} icon={<M n="swap_horiz" c="text-[15px]" />}>{busy ? "Moving…" : "Move"}</Button>
        <Button onClick={onClose}>Cancel</Button>
      </>}>
      <p className="text-xs text-ink-tertiary">From <b className="text-ink-secondary">{fromLabel}</b> · {max} here</p>
      <div><label className="block text-xs font-semibold text-ink-tertiary mb-1">To bin</label>
        {bins.length === 0
          ? <p className="text-xs text-ink-tertiary">No other bins at this location — add one in Inventory › Bins.</p>
          : <TeklySelect value={to} onChange={(e) => setTo(e.target.value)} aria-label="Destination bin" className={fld}>{bins.map((b) => <option key={b.id} value={b.id}>{b.name}</option>)}</TeklySelect>}
      </div>
      <BinScanField locationId={locationId} onBin={(b) => { if (b.id === fromBinId) setErr("That's the bin it's in now."); else setTo(b.id); }} />
      <div><label className="block text-xs font-semibold text-ink-tertiary mb-1">Quantity</label>
        <input type="number" min={1} max={max} value={qty} onChange={(e) => setQty(Number(e.target.value))} aria-label="Quantity to move" className={fld} /></div>
      {err && <div role="alert" className="rounded-lg bg-rose-50 border border-rose-200 text-rose-700 text-xs px-3 py-2">{err}</div>}
    </Dialog>
  );
}
