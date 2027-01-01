import { useEffect, useRef, useState } from "react";
import Drawer from "../../components/Drawer";
import Button from "../../components/Button";
import TeklySelect from "../../components/TeklySelect";
import UnitSerials from "../../components/UnitSerials";
import { LineBins, binsProblem, type PickedLine } from "../../components/BinPicker";
import { useBinsEnabled } from "../../hooks/useBins";
import { binsChanged, type BinPick } from "../../lib/stockBins";
import { M } from "../../components/Shell";
import { api, idempotencyKey } from "../../api/client";
import { useMe } from "../../context/Me";
import LeftOut from "./LeftOut";
import type { Product } from "./types";

// Return to supplier (POST /stock-docs/returns): stock leaves a warehouse and goes back to the
// supplier, who either credits our balance with them or refunds cash into one of our accounts.
// Customer returns are not this: they are made on the sale (Sales) and put stock back.
type Opt = { id: string; name: string };
type Line = { key: number; part_id: string; qty: number; serials: string[]; bins?: PickedLine };
let lineKey = 0;      // a line keeps its key when one above it goes, so its bins stay with it
const blankLine = (part_id = ""): Line => ({ key: ++lineKey, part_id, qty: 1, serials: [] });
export type Settlement = "balance" | "cash";

/** The request body: reason and note become the document's note; a serialized product's line is
 *  one line per unit, naming its id (the API takes one unit per line). */
export function supplierReturnBody(f: { supplier_id: string; warehouse_id: string; settlement: Settlement; account_id: string; reason: string; note: string },
  lines: { part_id: string; qty: number; serialized_item_id?: string; bins?: BinPick[] }[]) {
  const note = [f.reason.trim(), f.note.trim()].filter(Boolean).join(". ") || null;
  return {
    supplier_id: f.supplier_id, warehouse_id: f.warehouse_id, settlement: f.settlement,
    account_id: f.settlement === "cash" ? f.account_id : null, note, lines,
  };
}

export default function SupplierReturnModal({ products, preselected, leftOut = 0, onClose, onDone }: {
  products: Product[]; preselected: string[]; leftOut?: number; onClose: () => void; onDone: () => void;
}) {
  const { can } = useMe();
  // A cash refund lands in one of our accounts, which needs "View finance": without it that
  // option isn't offered at all (owner rule, like Orderry), only "Credit our balance".
  const canRefund = can("can_view_finance");
  const [suppliers, setSuppliers] = useState<Opt[]>([]);
  const [warehouses, setWarehouses] = useState<(Opt & { location_id?: string })[]>([]);
  const [accounts, setAccounts] = useState<Opt[] | null>(null);   // null = not allowed to see them
  const [f, setF] = useState({ supplier_id: "", warehouse_id: "", settlement: "balance" as Settlement, account_id: "", reason: "", note: "" });
  const [lines, setLines] = useState<Line[]>(preselected.length ? preselected.map((id) => blankLine(id)) : [blankLine()]);
  const [busy, setBusy] = useState(false); const [err, setErr] = useState<string | null>(null);
  const [reload, setReload] = useState(0);
  const saveKey = useRef(idempotencyKey());
  const set = (patch: Partial<typeof f>) => setF((x) => ({ ...x, ...patch }));

  useEffect(() => {
    api.get<any>("/suppliers").then((r) => setSuppliers(r.items || [])).catch(() => setSuppliers([]));
    api.get<any>("/settings/warehouses?kind=product").then((r) => {
      const items = (r.items || []).filter((w: any) => w.active !== false);
      setWarehouses(items);
      setF((x) => (x.warehouse_id ? x : { ...x, warehouse_id: (items.find((w: any) => w.is_default) || items[0])?.id || "" }));
    }).catch(() => setWarehouses([]));
    if (can("can_view_finance")) api.get<any>("/cash/accounts").then((r) => {
      const items = r.items || []; setAccounts(items); setF((x) => (x.account_id ? x : { ...x, account_id: items[0]?.id || "" }));
    }).catch(() => setAccounts(null));
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  const isSerialized = (pid: string) => !!products.find((p) => p.id === pid)?.serialized;
  const nameOf = (pid: string) => products.find((p) => p.id === pid)?.name || "this product";
  const fromLocation = warehouses.find((w) => w.id === f.warehouse_id)?.location_id;
  const binsOn = useBinsEnabled() && !!fromLocation;
  const setLine = (i: number, patch: Partial<Line>) => setLines((ls) => ls.map((l, j) => (j === i ? { ...l, ...patch } : l)));
  const why = !f.supplier_id ? "Choose the supplier it goes back to." : !f.warehouse_id ? "Choose the warehouse it leaves from."
    : f.settlement === "cash" && !f.account_id ? "Choose the account the refund goes into." : "";

  async function save() {
    if (why) { setErr(why); return; }
    const used = lines.filter((l) => l.part_id && l.qty > 0);
    if (!used.length) { setErr("Add at least one product line."); return; }
    const wrong = binsOn && binsProblem(used.filter((l) => !isSerialized(l.part_id)).map((l) => ({ name: nameOf(l.part_id), bins: l.bins })));
    if (wrong) { setErr(wrong); return; }
    setBusy(true); setErr(null);
    try {
      const out: { part_id: string; qty: number; serialized_item_id?: string; bins?: BinPick[] }[] = [];
      for (const l of used) {
        if (!isSerialized(l.part_id)) { out.push({ part_id: l.part_id, qty: l.qty, ...(binsOn && l.bins ? { bins: l.bins.picks } : {}) }); continue; }
        if (l.serials.length !== Math.floor(l.qty)) { setErr("Scan the IMEI / serial of each unit going back."); setBusy(false); return; }
        // the API takes one unit per line, by its id; the unit must be in stock in this warehouse
        const r = await api.get<{ items: { id: string; serial_number: string; status: string }[] }>(`/serials?part_id=${encodeURIComponent(l.part_id)}&status=in_stock`);
        for (const sn of l.serials) {
          const u = (r.items || []).find((x) => x.serial_number === sn && x.status === "in_stock");
          if (!u) { setErr(`${sn} isn't in stock.`); setBusy(false); return; }
          out.push({ part_id: l.part_id, qty: 1, serialized_item_id: u.id });
        }
      }
      await api.postOnce("/stock-docs/returns", supplierReturnBody(f, out), saveKey.current);   // a retry returns once
      onDone();
    } catch (e: any) { setErr(e.message || "Couldn't save the return"); setBusy(false); if (binsChanged(e)) setReload((n) => n + 1); }
  }

  const label = "block text-xs font-semibold text-ink-tertiary mb-1";
  const sel = "w-full glass-input h-9 rounded-xl px-3 text-xs";
  return (
    <Drawer label="New return to supplier" title="New return to supplier" onClose={onClose}
      sub="Stock goes back to the supplier. Customer returns are made on the sale."
      footer={<>
        <Button variant="primary" onClick={save} busy={busy} disabled={!!why}>Return to supplier</Button>
        <Button onClick={onClose}>Cancel</Button>
        {why && <span className="text-xs text-ink-tertiary">{why}</span>}
      </>}>
      {err && <div role="alert" className="rounded-lg bg-rose-50 border border-rose-200 text-rose-700 text-xs px-3 py-2">{err}</div>}
      <div className="grid grid-cols-2 gap-3">
        <div><label htmlFor="sr-supplier" className={label}>Supplier</label>
          <TeklySelect id="sr-supplier" aria-label="Supplier" value={f.supplier_id} onChange={(e) => set({ supplier_id: e.target.value })} className={sel}>
            <option value="">{suppliers.length ? "Choose a supplier…" : "No suppliers yet"}</option>
            {suppliers.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
          </TeklySelect></div>
        <div><label htmlFor="sr-warehouse" className={label}>From warehouse</label>
          <TeklySelect id="sr-warehouse" aria-label="From warehouse" value={f.warehouse_id} onChange={(e) => set({ warehouse_id: e.target.value })} className={sel}>
            {!warehouses.length && <option value="">No warehouse</option>}
            {warehouses.map((w) => <option key={w.id} value={w.id}>{w.name}</option>)}
          </TeklySelect></div>
      </div>

      <fieldset>
        <legend className={label}>Settlement</legend>
        <div className="space-y-1.5">
          <label className="flex items-center gap-2 text-xs text-ink-primary">
            <input type="radio" name="sr-settle" checked={f.settlement === "balance"} onChange={() => set({ settlement: "balance" })} />
            Credit our balance with the supplier
          </label>
          {canRefund && <label className={`flex items-center gap-2 text-xs ${accounts ? "text-ink-primary" : "text-ink-disabled"}`}>
            <input type="radio" name="sr-settle" disabled={!accounts} checked={f.settlement === "cash"} onChange={() => set({ settlement: "cash" })} />
            The supplier refunds us now
          </label>}
        </div>
        {f.settlement === "cash" && accounts && (
          <div className="mt-2"><label htmlFor="sr-account" className={label}>Refund goes into</label>
            <TeklySelect id="sr-account" aria-label="Refund goes into" value={f.account_id} onChange={(e) => set({ account_id: e.target.value })} className={sel}>
              {!accounts.length && <option value="">No accounts</option>}
              {accounts.map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}
            </TeklySelect></div>
        )}
      </fieldset>

      <div><label htmlFor="sr-reason" className={label}>Reason</label>
        <input id="sr-reason" value={f.reason} onChange={(e) => set({ reason: e.target.value })} placeholder="Faulty / wrong item / overstock" className={sel} /></div>

      <div>
        <div className="flex items-center justify-between mb-1"><span className="text-xs font-semibold text-ink-tertiary">Products</span>
          <button type="button" onClick={() => setLines((ls) => [...ls, blankLine()])} className="text-primary text-xs font-semibold flex items-center gap-1"><M n="add" c="text-sm" />Add line</button></div>
        <LeftOut n={leftOut} />
        <div className="space-y-2">
          {lines.map((l, i) => (
            <div key={l.key}>
              <div className="flex items-center gap-2">
                <TeklySelect aria-label={`Product ${i + 1}`} value={l.part_id} onChange={(e) => setLine(i, { part_id: e.target.value, serials: [], bins: undefined })} className="flex-1 min-w-0 glass-input h-9 rounded-xl px-3 text-xs">
                  <option value="">Select product…</option>
                  {products.map((p) => <option key={p.id} value={p.id}>{p.name}{p.sku ? ` (${p.sku})` : ""}</option>)}
                </TeklySelect>
                <input type="number" min={1} aria-label={`Quantity ${i + 1}`} value={l.qty} onChange={(e) => setLine(i, { qty: Number(e.target.value) })} className="w-20 glass-input h-9 rounded-xl px-3 text-xs text-right" />
                <button type="button" aria-label="Remove line" onClick={() => setLines((ls) => ls.filter((_, j) => j !== i))} className="w-8 h-8 rounded-lg hover:bg-rose-50 text-ink-tertiary hover:text-rose-600 flex items-center justify-center"><M n="delete" c="text-sm" /></button>
              </div>
              {l.part_id && isSerialized(l.part_id) && (
                <UnitSerials partId={l.part_id} need={Math.max(0, Math.floor(l.qty))} value={l.serials} status="in_stock" showBins={binsOn}
                  label={nameOf(l.part_id)} onChange={(v) => setLine(i, { serials: v })} />
              )}
              {binsOn && l.part_id && !isSerialized(l.part_id) && (
                <LineBins partId={l.part_id} locationId={fromLocation!} warehouseId={f.warehouse_id} reload={reload} qty={l.qty} value={l.bins} label={nameOf(l.part_id)}
                  onPicked={(bins) => setLine(i, { bins })} onQty={(qty) => setLine(i, { qty })} />
              )}
            </div>
          ))}
        </div>
      </div>

      <div><label htmlFor="sr-note" className={label}>Note</label>
        <textarea id="sr-note" value={f.note} onChange={(e) => set({ note: e.target.value })} rows={2} placeholder="RMA number, courier, anything the supplier asked for" className={`${sel} !h-auto py-2`} /></div>
    </Drawer>
  );
}
