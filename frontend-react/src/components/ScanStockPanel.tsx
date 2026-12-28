import { useEffect, useRef, useState } from "react";
import TeklySelect from "./TeklySelect";
import { M } from "./Shell";
import Dialog from "./Dialog";
import { api } from "../api/client";
import ScanButton from "./ScanButton";
import { loadFailed } from "../lib/notice";
import { useMe } from "../context/Me";

/**
 * Phase 2 — hands-free stock posting. Pick a location + movement type once, then
 * scan parts one after another (USB keyboard-wedge, Enter per scan); each posts
 * to /inventory/scan-adjust and drops into a running log. No part-id lookups.
 */
type Loc = { id: string; name: string };
type Row = { code: string; ok: boolean; msg: string };

export default function ScanStockPanel({ onClose, onPosted }: { onClose: () => void; onPosted?: () => void }) {
  const [locs, setLocs] = useState<Loc[]>([]);
  const [loc, setLoc] = useState("");
  const [mode, setMode] = useState<"receive" | "writeoff" | "adjust">("receive");
  const [qty, setQty] = useState(1);
  const [code, setCode] = useState("");
  const [serial, setSerial] = useState("");    // QA F2: a serialized item coming in names its IMEI / serial
  const [log, setLog] = useState<Row[]>([]);
  const ref = useRef<HTMLInputElement | null>(null);
  // The exact code of the last refused scan, if any. Kept in a ref — not state — because the camera
  // path calls setCode and post in the same step, so post() must decide synchronously what a refused
  // scan leaves behind; reading state here would still see the value from before this scan.
  const refusedRef = useRef<string>("");
  // The cost and the serial each belong to the code they were entered against — their OWN owner, so an
  // IMEI can't follow a cost (or the reverse) onto a different phone. Set to whatever's in the box when
  // that field is typed, and to the refused code on a refusal. "" means it was typed with an empty box
  // → it goes to the next scan. A scan sends a field only when its code matches that field's owner; a
  // different code drops and clears that field on its own.
  const costCodeRef = useRef<string>("");
  const serialCodeRef = useRef<string>("");
  const { can } = useMe();
  // B-01 hole: an item with no saved cost can't be received without a cost. Staff who may see prices
  // get an optional box (blank = average, 0 = free); staff who can't see prices get no box, and a
  // message they can act on instead of the raw "enter a cost" refusal they can't satisfy.
  const canCost = can("can_view_purchase_price");
  const [cost, setCost] = useState<number | "">("");

  useEffect(() => {
    api.get<any>("/staff/locations").then((r) => {
      const items = r.items || r || [];
      setLocs(items); if (items[0]) setLoc(items[0].id);
    }).catch(loadFailed("locations"));
    ref.current?.focus();
  }, []);

  async function post(scanned?: string) {
    const c = (scanned ?? code).trim();
    if (!c || !loc) return;
    // The cost and the serial each belong to the code they were entered against, and are sent only
    // when this scan's code is that owner ("" = typed with an empty box → this scan). Each is judged
    // on its own, so a cost for one phone can't carry another phone's IMEI. Decide here, synchronously
    // — the camera calls setCode + post together, so a later setState would be too late.
    const costMine = costCodeRef.current === "" || costCodeRef.current === c;
    const serialMine = serialCodeRef.current === "" || serialCodeRef.current === c;
    const useCost: number | "" = costMine ? cost : "";
    const useSerial = serialMine ? serial.trim() : "";
    if (!costMine) setCost("");
    if (!serialMine) setSerial("");
    try {
      const r = await api.post<any>("/inventory/scan-adjust", { code: c, location_id: loc, movement_type: mode,
        ...(canCost && useCost !== "" ? { unit_cost: Number(useCost) } : {}),
        ...(useSerial ? { qty: 1, serials: [useSerial] } : { qty }) });
      setLog((l) => [{ code: c, ok: true, msg: `${r.part_name} → ${r.qty_available} on hand` }, ...l].slice(0, 40));
      onPosted?.();
      // Success: clear the scan line, cost, serial and both remembered codes, so the next item starts
      // clean and can't inherit this one's cost or serial.
      setCode(""); setSerial(""); setCost(""); refusedRef.current = ""; costCodeRef.current = ""; serialCodeRef.current = "";
    } catch (e: any) {
      setLog((l) => [{ code: c, ok: false, msg: friendly(e.message) || "No match" }, ...l].slice(0, 40));
      // Refusal: remember this code and keep its cost/serial, which now belong to it, so a cost can be
      // set and the SAME code scanned again without re-typing. The code box is re-selected (here and on
      // every focus/mousedown while this stands) so a USB scan REPLACES it instead of appending ("N5-…N5-…").
      refusedRef.current = c; costCodeRef.current = c; serialCodeRef.current = c;
    }
    ref.current?.focus();
    if (refusedRef.current) ref.current?.select();
  }

  // Turn the backend's "no earlier cost to fall back on" refusal into words each role can act on.
  function friendly(msg?: string) {
    if (msg && /no earlier cost/i.test(msg)) {
      return canCost
        ? "No saved cost yet — type a unit cost above (0 for free stock), then scan again."
        : "No price set for this item yet, so it can't be received here. Ask someone who can set prices to add one first.";
    }
    return msg;
  }

  const verb = { receive: "Receive", writeoff: "Write off", adjust: "Count / adjust" }[mode];

  return (
    <Dialog title={<span className="flex items-center gap-2"><M n="qr_code_scanner" c="text-base text-primary" />Scan to stock</span>} label="Scan to stock" onClose={onClose} size="sm" z={70}>
        <div className="space-y-3">
          <div className="grid grid-cols-2 gap-2">
            <div><label className="block text-xs font-semibold text-ink-tertiary mb-1">Location</label>
              <TeklySelect value={loc} onChange={(e) => setLoc(e.target.value)} className="glass-input rounded-xl px-3 py-2 text-xs w-full">{locs.map((l) => <option key={l.id} value={l.id}>{l.name}</option>)}</TeklySelect></div>
            <div><label className="block text-xs font-semibold text-ink-tertiary mb-1">Action</label>
              <TeklySelect value={mode} onChange={(e) => { setMode(e.target.value as any); setCost(""); setSerial(""); setCode(""); refusedRef.current = ""; costCodeRef.current = ""; serialCodeRef.current = ""; }} className="glass-input rounded-xl px-3 py-2 text-xs w-full">
                <option value="receive">Receive</option><option value="writeoff">Write off</option><option value="adjust">Count / adjust</option></TeklySelect></div>
          </div>
          <div className="flex items-end gap-2">
            <div className="w-20"><label className="block text-xs font-semibold text-ink-tertiary mb-1">Qty</label>
              <input type="number" min={1} value={qty} onChange={(e) => setQty(Math.max(1, Number(e.target.value) || 1))} className="glass-input rounded-xl px-3 py-2 text-xs w-full font-mono" /></div>
            <div className="flex-1"><label className="block text-xs font-semibold text-ink-tertiary mb-1">Scan / type code</label>
              <input ref={ref} value={code}
                onChange={(e) => setCode(e.target.value)}
                // On blur (NOT per keystroke — a USB scanner types letter by letter, and the first
                // letter would wipe it mid-scan): if the box holds a different code, drop a kept serial
                // that belonged to the old one, so nobody thinks the old phone's IMEI will be sent.
                // post() is the real guard — it never sends a serial that belongs to another code.
                onBlur={() => { if (code.trim() && serialCodeRef.current && serialCodeRef.current !== code.trim()) setSerial(""); }}
                onKeyDown={(e) => { if (e.key === "Enter") post(); }}
                // While a refusal stands, keep the box text selected so the next scan REPLACES it. On
                // mousedown we preventDefault (Chrome otherwise drops the selection on mouseup, after
                // onClick has run, leaving the caret mid-text → "PRPROBE-BOBE-A") then focus + select;
                // onFocus covers tabbing in.
                onFocus={() => { if (refusedRef.current) ref.current?.select(); }}
                onMouseDown={(e) => { if (refusedRef.current) { e.preventDefault(); ref.current?.focus(); ref.current?.select(); } }}
                placeholder="SKU / barcode" className="glass-input rounded-xl px-3 py-2 text-xs w-full font-mono" /></div>
            <ScanButton title="Scan with camera" onScan={(c) => { setCode(c); post(c); }} />
          </div>
          {canCost && mode !== "writeoff" && (
            <div><label className="block text-xs font-semibold text-ink-tertiary mb-1">Unit cost (optional)</label>
              <input type="number" min={0} value={cost}
                // Tie this cost to the code in the box right now; Enter here posts that code, so after a
                // refusal the person can type a cost and press Enter without going back to the code box.
                onChange={(e) => { setCost(e.target.value === "" ? "" : Math.max(0, Number(e.target.value) || 0)); costCodeRef.current = code; }}
                onKeyDown={(e) => { if (e.key === "Enter") post(); }}
                placeholder="avg" title="Blank uses the product's average cost; 0 = free stock. Needed only for an item with no saved cost yet." className="glass-input rounded-xl px-3 py-2 text-xs w-full font-mono" /></div>
          )}
          {mode !== "writeoff" && (
            <div><label className="block text-xs font-semibold text-ink-tertiary mb-1">IMEI / serial (serial-tracked items)</label>
              <input value={serial} onChange={(e) => { setSerial(e.target.value); serialCodeRef.current = code; }} placeholder="Fill in before scanning a phone's barcode" className="glass-input rounded-lg px-3 py-2 text-sm w-full font-mono" /></div>
          )}
          <div className="text-xs text-ink-tertiary">{verb} {qty} to the selected location per scan. Enter posts each one. To write off a phone, scan its IMEI.</div>
          {log.length > 0 && (
            <div className="max-h-52 overflow-y-auto rounded-lg border border-slate-200/70 divide-y divide-slate-100">
              {log.map((r, i) => (
                <div key={i} className="flex items-center gap-2 px-2.5 py-1.5 text-xs">
                  <M n={r.ok ? "check_circle" : "error"} c={`text-sm ${r.ok ? "text-emerald-500" : "text-rose-500"}`} />
                  <span className="font-mono text-ink-secondary">{r.code}</span>
                  <span className={`ml-auto ${r.ok ? "text-ink-primary" : "text-rose-600"}`}>{r.msg}</span>
                </div>
              ))}
            </div>
          )}
        </div>
    </Dialog>
  );
}
