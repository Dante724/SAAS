import { useEffect, useRef, useState } from "react";
import ControlButton from "../../components/ControlButton";
import TeklySelect from "../../components/TeklySelect";
import UnitSerials from "../../components/UnitSerials";
import { LineBins, binsProblem, type PickedLine } from "../../components/BinPicker";
import { useBinsEnabled } from "../../hooks/useBins";
import { binsChanged, type BinPick } from "../../lib/stockBins";
import { M } from "../../components/Shell";
import { api, idempotencyKey } from "../../api/client";
import { useMe } from "../../context/Me";
import { loadFailed } from "../../lib/notice";
import { INPUT, LABEL } from "../orders/jobSheet";
import LeftOut from "./LeftOut";
import { ProductSelect, useProducts } from "./products";
import { Said, SheetDrawer, homePlace, saveError, warehouseName, type WarehouseOpt } from "./ui";
import type { Product } from "./types";

// Return to supplier (POST /stock-docs/returns): stock leaves a warehouse and goes back to the
// supplier, who either credits our balance with them or refunds cash into one of our accounts.
// Customer returns are not this: they are made on the sale (Sales) and put stock back.
type Opt = { id: string; name: string };
type Line = { key: number; part_id: string; qty: string; serials: string[]; bins?: PickedLine };
let lineKey = 0;      // a line keeps its key when one above it goes, so its bins stay with it
const blankLine = (part_id = ""): Line => ({ key: ++lineKey, part_id, qty: "1", serials: [] });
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
  const { can, me } = useMe();
  // A cash refund is income into one of our accounts: a role that can't see the accounts or record
  // income isn't offered it at all (owner rule, like Orderry), only "Credit our balance".
  const canRefund = can("can_view_finance") && can("can_create_incomes");
  const [suppliers, setSuppliers] = useState<Opt[]>([]);
  const [warehouses, setWarehouses] = useState<WarehouseOpt[]>([]);
  const [places, setPlaces] = useState<Opt[]>([]);
  const [accounts, setAccounts] = useState<Opt[] | null>(null);   // null = not loaded
  const [f, setF] = useState({ supplier_id: "", warehouse_id: "", settlement: "balance" as Settlement, account_id: "", reason: "", note: "" });
  const [lines, setLines] = useState<Line[]>(preselected.length ? preselected.map((id) => blankLine(id)) : [blankLine()]);
  const [busy, setBusy] = useState(false); const [err, setErr] = useState<string | null>(null);
  const [reload, setReload] = useState(0);
  const saveKey = useRef(idempotencyKey());
  const set = (patch: Partial<typeof f>) => setF((x) => ({ ...x, ...patch }));

  useEffect(() => {
    api.get<any>("/suppliers").then((r) => setSuppliers(r.items || [])).catch(loadFailed("suppliers"));
    Promise.all([api.get<any>("/settings/warehouses?kind=product"), api.get<any>("/staff/locations?reachable=1").catch(() => null)]).then(([r, p]) => {
      const mine: Opt[] | null = p ? p.items || [] : null;
      // only what this person can take stock from
      const items: WarehouseOpt[] = (r.items || []).filter((w: any) => w.active !== false && (!mine?.length || !w.location_id || mine.some((l) => l.id === w.location_id)));
      setPlaces(mine || []); setWarehouses(items);
      const here = homePlace(mine || [], me?.location_id), at = items.filter((w) => w.location_id === here), from = at.length ? at : items;
      setF((x) => (x.warehouse_id ? x : { ...x, warehouse_id: (from.find((w) => w.is_default) || from[0])?.id || "" }));
    }).catch(loadFailed("locations"));
    if (canRefund) api.get<any>("/cash/accounts").then((r) => {
      const items = r.items || []; setAccounts(items); setF((x) => (x.account_id ? x : { ...x, account_id: items[0]?.id || "" }));
    }).catch(loadFailed("accounts"));
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  const pool = useProducts(products, { stocked: true });
  const isSerialized = (pid: string) => !!pool.get(pid)?.serialized || lines.some((l) => l.part_id === pid && l.serials.length > 0);
  const nameOf = (pid: string) => pool.get(pid)?.name || "this product";
  const fromLocation = warehouses.find((w) => w.id === f.warehouse_id)?.location_id;
  const binsOn = useBinsEnabled() && !!fromLocation;
  const setLine = (i: number, patch: Partial<Line>) => setLines((ls) => ls.map((l, j) => (j === i ? { ...l, ...patch } : l)));
  const why = !f.supplier_id ? "Choose the supplier it goes back to." : !f.warehouse_id ? "Choose where it leaves from."
    : f.settlement === "cash" && !f.account_id ? "Choose the account the refund goes into." : "";

  async function save() {
    if (why) { setErr(why); return; }
    const chosen = lines.filter((l) => l.part_id);
    const odd = chosen.find((l) => !(Number(l.qty) >= 0) || !l.qty.trim());
    if (odd) { setErr(`Type a quantity for ${nameOf(odd.part_id)}.`); return; }
    const used = chosen.map((l) => ({ ...l, qty: Number(l.qty) })).filter((l) => l.qty > 0);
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
    } catch (e: any) { setErr(saveError(e, saveKey, "Couldn't save the return. Try again.")); setBusy(false); if (binsChanged(e)) setReload((n) => n + 1); }
  }

  const placeOf = (id?: string) => places.find((l) => l.id === id)?.name;
  return (
    <SheetDrawer label="New return to supplier" title="Return to supplier" onClose={onClose}
      sub="Stock goes back to the supplier. Customer returns are made on the sale."
      footer={<>
        <ControlButton variant="main" onClick={save} busy={busy} disabled={!!why}>Return to supplier</ControlButton>
        <ControlButton onClick={onClose}>Cancel</ControlButton>
        {why && <span className="text-label text-ink-tertiary">{why}</span>}
      </>}>
      <Said err={err} list={{ tab: "returns", word: "returns" }} />
      <div className="grid grid-cols-2 gap-x-5 gap-y-4 max-sm:grid-cols-1">
        <div><label htmlFor="sr-supplier" className={LABEL}>Supplier</label>
          <TeklySelect id="sr-supplier" aria-label="Supplier" value={f.supplier_id} onChange={(e) => set({ supplier_id: e.target.value })} className={INPUT}>
            <option value="">{suppliers.length ? "Choose a supplier…" : "No suppliers yet"}</option>
            {suppliers.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
          </TeklySelect></div>
        <div><label htmlFor="sr-warehouse" className={LABEL}>From</label>
          <TeklySelect id="sr-warehouse" aria-label="From" value={f.warehouse_id} onChange={(e) => { set({ warehouse_id: e.target.value }); setLines((ls) => ls.map((l) => ({ ...l, serials: [], bins: undefined }))); }} className={INPUT}>
            {!warehouses.length && <option value="">No locations</option>}
            {warehouses.map((w) => <option key={w.id} value={w.id}>{warehouseName(w, warehouses, placeOf)}</option>)}
          </TeklySelect></div>
      </div>

      <fieldset>
        <legend className={LABEL}>How they settle it</legend>
        <div className="space-y-2">
          <label className="flex items-center gap-2 text-sm text-ink-primary">
            <input type="radio" name="sr-settle" checked={f.settlement === "balance"} onChange={() => set({ settlement: "balance" })} />
            Credit our balance with the supplier
          </label>
          {canRefund && <label className="flex items-center gap-2 text-sm text-ink-primary">
            <input type="radio" name="sr-settle" checked={f.settlement === "cash"} onChange={() => set({ settlement: "cash" })} />
            The supplier refunds us now
          </label>}
        </div>
        {f.settlement === "cash" && accounts && (
          <div className="mt-3 sm:w-1/2 sm:pr-2.5"><label htmlFor="sr-account" className={LABEL}>Refund goes into</label>
            <TeklySelect id="sr-account" aria-label="Refund goes into" value={f.account_id} onChange={(e) => set({ account_id: e.target.value })} className={INPUT}>
              {!accounts.length && <option value="">No accounts</option>}
              {accounts.map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}
            </TeklySelect></div>
        )}
      </fieldset>

      <section aria-label="Products" className="border-t border-hairline pt-5">
        <h3 className="mb-3 text-base font-semibold text-ink-primary">Products</h3>
        <LeftOut n={leftOut} />
        <div className="space-y-2.5">
          {lines.map((l, i) => (
            <div key={l.key}>
              <div className="flex items-center gap-2.5">
                <ProductSelect pool={pool} label={`Product ${i + 1}`} value={l.part_id} className="glass-input min-w-0 flex-1"
                  onPick={(id) => setLine(i, { part_id: id, serials: [], bins: undefined })} />
                <input type="number" min={1} aria-label={`Quantity ${i + 1}`} value={l.qty} onChange={(e) => setLine(i, { qty: e.target.value })} className="glass-input w-20 text-right tabular-nums" />
                <button type="button" aria-label="Remove line" onClick={() => setLines((ls) => ls.filter((_, j) => j !== i))} className="hit44 grid h-[34px] w-[34px] shrink-0 place-items-center rounded-md text-ink-tertiary hover:bg-slate-100 hover:text-rose-600"><M n="delete" c="text-base" /></button>
              </div>
              {l.part_id && isSerialized(l.part_id) && (
                <UnitSerials partId={l.part_id} need={Math.max(0, Math.floor(Number(l.qty) || 0))} value={l.serials} status="in_stock" showBins={binsOn}
                  label={nameOf(l.part_id)} onChange={(v) => setLine(i, { serials: v })} />
              )}
              {binsOn && l.part_id && !isSerialized(l.part_id) && (
                <LineBins partId={l.part_id} locationId={fromLocation!} warehouseId={f.warehouse_id} reload={reload} qty={Number(l.qty) || 0} value={l.bins} label={nameOf(l.part_id)}
                  onPicked={(bins) => setLine(i, { bins })} onQty={(n) => setLine(i, { qty: String(n) })} />
              )}
            </div>
          ))}
        </div>
        <ControlButton className="mt-3" onClick={() => setLines((ls) => [...ls, blankLine()])} icon={<M n="add" c="text-base" />}>Add line</ControlButton>
      </section>

      <div className="grid grid-cols-2 gap-x-5 gap-y-4 border-t border-hairline pt-5 max-sm:grid-cols-1">
        <div><label htmlFor="sr-reason" className={LABEL}>Reason</label>
          <input id="sr-reason" value={f.reason} onChange={(e) => set({ reason: e.target.value })} placeholder="Faulty, wrong item or too many" className={INPUT} /></div>
        <div><label htmlFor="sr-note" className={LABEL}>Note</label>
          <textarea id="sr-note" value={f.note} onChange={(e) => set({ note: e.target.value })} rows={1} placeholder="Return number, courier" className={INPUT} /></div>
      </div>
    </SheetDrawer>
  );
}
