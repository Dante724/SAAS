import { useEffect, useRef, useState } from "react";
import TeklySelect from "../../components/TeklySelect";
import ControlButton from "../../components/ControlButton";
import { BODY, HEAD } from "../../components/Sheet";
import { M } from "../../components/Shell";
import { api, idempotencyKey } from "../../api/client";
import { alertDialog } from "../../lib/dialog";
import DateField from "../../components/DateField";
import { Product, Supplier, money } from "./types";
import PasteImport, { ImportedLine } from "./PasteImport";
import { useMe } from "../../context/Me";
import { loadFailed } from "../../lib/notice";
import { FIELD_LABELS, FIELD_ORDER, fileToGrid, gridToRows, mapByHeader, knownCost, postingCost, type PasteField } from "./pasteMap";
import { INPUT, LABEL } from "../orders/jobSheet";
import { TEXT_BTN } from "../timesheets/parts";
import { Lines, Said, SheetDrawer, homePlace } from "./ui";

/** Create a purchase order: supplier, location and lines, then POST /inventory/po. */
type Loc = { id: string; name: string };
// cost "" = blank (use the product's average cost on receipt, never silently 0); a typed 0 is a free line (B6).
type Row = { part_id: string; qty: number; cost: number | "" };

export default function NewPODrawer({ products, onClose, onCreated }:
  { products: Product[]; onClose: () => void; onCreated: () => void }) {
  const [suppliers, setSuppliers] = useState<Supplier[]>([]);
  const [locs, setLocs] = useState<Loc[]>([]);
  const [supplierId, setSupplierId] = useState("");
  const [locId, setLocId] = useState("");
  const [onCredit, setOnCredit] = useState(true);
  const [expected, setExpected] = useState("");
  const [rows, setRows] = useState<Row[]>([{ part_id: "", qty: 1, cost: "" }]);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [pool, setPool] = useState<Product[]>(products);
  // inline quick-create so an empty system is never a dead end
  const [newSup, setNewSup] = useState(false); const [supName, setSupName] = useState(""); const [supBusy, setSupBusy] = useState(false);
  const { can, me } = useMe();
  const canStock = can("can_manage_inventory"), canCreate = can("can_create_products");   // adding a supplier and matching a sheet need the first
  const saveKey = useRef(idempotencyKey());           // a double click or a retry makes one order
  const [pasting, setPasting] = useState(false);       // 13b: paste the supplier's sheet
  const [newProd, setNewProd] = useState(false); const [prodName, setProdName] = useState(""); const [prodCost, setProdCost] = useState(""); const [prodBusy, setProdBusy] = useState(false);
  // lines from a supplier's Excel/CSV: same column mapping as postings, remembered per supplier
  const [sheet, setSheet] = useState<{ name: string; headers: string[]; grid: string[][]; map: PasteField[] } | null>(null);
  const [unmatched, setUnmatched] = useState<string[]>([]);
  const sheetRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    api.get<any>("/suppliers").then((r) => setSuppliers(r.items || r || [])).catch(loadFailed("suppliers"));
    api.get<any>("/staff/locations").then((r) => { const it = r.items || r || []; setLocs(it); setLocId(homePlace(it, me?.location_id)); }).catch(loadFailed("locations"));
    // The stock page's list may be filtered or still on its way, so the form always reads the whole one.
    api.get<any>("/catalog/products").then((r) => setPool(r.items || [])).catch(loadFailed("products"));
  }, []);

  // 13b: imported lines fill the empty first row, then append; new products join the picker.
  function addImported(lines: ImportedLine[]) {
    setPool((xs) => [...xs, ...lines.filter((l) => l.created && !xs.some((x) => x.id === l.part_id)).map((l) => ({ id: l.part_id, name: l.name, cost_price: l.cost } as any))]);
    setRows((rs) => [...rs.filter((r) => r.part_id), ...lines.map((l): Row => ({ part_id: l.part_id, qty: l.qty, cost: l.cost ?? "" }))]);
    setPasting(false);
  }
  const setRow = (i: number, patch: Partial<Row>) => setRows((rs) => rs.map((r, j) => j === i ? { ...r, ...patch } : r));
  const addRow = () => setRows((rs) => [...rs, { part_id: "", qty: 1, cost: "" }]);
  const delRow = (i: number) => setRows((rs) => rs.filter((_, j) => j !== i));
  const total = rows.reduce((n, r) => n + (r.qty > 0 ? r.qty : 0) * (r.cost || 0), 0);

  // when a product is chosen, prefill a real cost if the product has one; otherwise leave the line
  // blank (never 0) so a never-priced product — or one whose cost is hidden from the role — is not
  // saved and received as free (B6).
  function pickPart(i: number, pid: string) {
    const p = pool.find((x) => x.id === pid) as any;
    // A cost typed before the product was picked is the supplier's price: it stays.
    setRows((rs) => rs.map((r, j) => (j === i ? { ...r, part_id: pid, cost: !r.part_id && r.cost !== "" ? r.cost : knownCost(p) } : r)));
  }

  async function save(draft = false) {
    setErr(null);
    if (!supplierId) return setErr("Pick a supplier.");
    if (!locId) return setErr("Pick a location.");
    const lines = rows.filter((r) => r.part_id && r.qty > 0).map((r) => ({ part_id: r.part_id, qty_ordered: r.qty, unit_cost: (r.cost === "" || r.cost == null) ? null : Number(r.cost) }));
    if (lines.length === 0) return setErr("Add at least one product line.");
    setBusy(true);
    try {
      const r = await api.postOnce<{ po_number?: string; needs_approval?: boolean }>("/inventory/po", { supplier_id: supplierId, location_id: locId, on_credit: onCredit, expected_at: expected || null, draft, lines }, saveKey.current);
      onCreated();
      if (r?.needs_approval) await alertDialog(`${r.po_number || "This order"} is saved as a draft. It is over your approval limit, so a manager has been asked to approve it before it is ordered.`, "Waiting for approval");
    } catch (e: any) { setErr(e.message || "Couldn't create the purchase order. Try again."); setBusy(false); }
  }

  const supQ = (first: boolean) => (supplierId ? `${first ? "?" : "&"}supplier_id=${encodeURIComponent(supplierId)}` : "");
  async function onSheet(e: any) {
    const f = e.target.files?.[0]; if (!f) return;
    setErr(null); setUnmatched([]); setBusy(true);
    try {
      const fd = new FormData(); fd.append("file", f);
      const r = await api.postForm<any>(`/imports/parse?kind=po${supQ(false)}`, fd);
      const { grid, map } = fileToGrid(r.headers || [], r.rows || [], r.suggested || {});
      setSheet({ name: r.file_name || f.name, headers: r.headers || [], grid, map });
    } catch (e: any) { setErr(e.message || "Couldn't read that file"); }
    finally { setBusy(false); if (sheetRef.current) sheetRef.current.value = ""; }
  }
  function remapSheet(col: number, field: PasteField) {
    if (!sheet) return;
    const map = sheet.map.map((f, c) => (field !== "ignore" && f === field && c !== col ? "ignore" : f)) as PasteField[];
    map[col] = field;
    setSheet({ ...sheet, map });
    api.put(`/imports/po/mapping${supQ(true)}`, { mapping: mapByHeader(sheet.headers, map) }).catch(() => { /* silent: remembering the column mapping is only a convenience */ });
  }
  async function matchSheet() {
    if (!sheet) return;
    const lines = gridToRows(sheet.grid, sheet.map).filter((x) => x.qty > 0);
    if (!lines.length) return setErr("No lines with a product and a quantity. Check the column mapping.");
    setBusy(true); setErr(null);
    try {
      const r = await api.post<any>("/inventory/postings/preview", { rows: lines.map((x) => ({ code: x.code || null, mpn: x.mpn || null, name: x.name || null, qty: x.qty, purchase_price: postingCost(x.purchase_price) })) });
      const found: Row[] = []; const missing: string[] = [];
      (r.rows || []).forEach((m: any, i: number) => {
        if (m.match_status === "matched" && m.part_id) {
          const p = pool.find((x) => x.id === m.part_id) as any;
          // the typed sheet cost wins (a deliberate 0 stays 0); a blank sheet cell falls back to the
          // product's known cost, else stays blank — never a silent 0.
          const typed = postingCost(lines[i].purchase_price);
          found.push({ part_id: m.part_id, qty: lines[i].qty, cost: typed !== null ? typed : knownCost(p) });
        } else missing.push(lines[i].name || lines[i].code || lines[i].mpn);
      });
      setRows((rs) => [...rs.filter((x) => x.part_id), ...found].length ? [...rs.filter((x) => x.part_id), ...found] : [{ part_id: "", qty: 1, cost: "" }]);
      setUnmatched(missing); setSheet(null);
    } catch (e: any) { setErr(e.message || "Couldn't match the lines"); }
    finally { setBusy(false); }
  }

  async function addSupplier() {
    const name = supName.trim();
    if (!name) return;
    setSupBusy(true);
    try {
      const s = await api.post<any>("/suppliers", { name });
      const created = { id: s.id || s.supplier?.id, name: s.name || name };
      setSuppliers((xs) => [...xs, created].sort((a, b) => (a.name || "").localeCompare(b.name || "")));
      setSupplierId(created.id); setNewSup(false); setSupName("");
    } catch (e: any) { setErr(e.message || "Couldn't add supplier"); } finally { setSupBusy(false); }
  }

  async function addProduct() {
    const name = prodName.trim();
    if (!name) return;
    setProdBusy(true);
    // a blank cost makes a product with no cost yet and a blank line (received at the average, never
    // a silent 0); a typed 0 makes a free line on purpose.
    const pc: number | "" = prodCost.trim() === "" ? "" : Math.max(0, Number(prodCost) || 0);
    try {
      const p = await api.post<any>("/inventory/parts", { name, ...(pc === "" ? {} : { cost_price: pc }) });
      const created: any = { id: p.id || p.part?.id, name: p.name || name, cost_price: pc === "" ? null : pc };
      setPool((xs) => [...xs, created]);
      // drop it into the first empty line
      setRows((rs) => { const i = rs.findIndex((r) => !r.part_id); const j = i >= 0 ? i : rs.length; const base: Row[] = i >= 0 ? rs : [...rs, { part_id: "", qty: 1, cost: "" }]; return base.map((r, k) => k === j ? { ...r, part_id: created.id, cost: pc } : r); });
      setNewProd(false); setProdName(""); setProdCost("");
    } catch (e: any) { setErr(e.message || "Couldn't add product"); } finally { setProdBusy(false); }
  }

  return (
    <SheetDrawer title="Purchase order" label="New purchase order" onClose={onClose}
      footer={<>
        {/* A refusal sits above the buttons, so it is never scrolled out of view at the foot of a long form. */}
        {err && <div className="-mb-2 w-full"><Said err={err} /></div>}
        <ControlButton variant="main" onClick={() => save(false)} busy={busy}>{busy ? "Creating…" : "Create and order"}</ControlButton>
        <ControlButton onClick={() => save(true)} disabled={busy}>Save as draft</ControlButton>
        <ControlButton onClick={onClose}>Cancel</ControlButton>
        <span className="ml-auto text-sm font-medium tabular-nums text-ink-primary">Total {money(total)}</span>
      </>}>
      <div className="grid grid-cols-2 gap-x-5 gap-y-4 max-sm:grid-cols-1">
        <div>
          <div className="flex items-baseline justify-between"><label htmlFor="po-supplier" className={LABEL}>Supplier</label>
            {canStock && <button type="button" onClick={() => setNewSup((v) => !v)} className={TEXT_BTN}>{newSup ? "Cancel" : "Add supplier"}</button>}</div>
          {newSup ? (
            <div className="flex gap-2">
              <input id="po-supplier" autoFocus value={supName} onChange={(e) => setSupName(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter") addSupplier(); }} placeholder="Supplier name" className={INPUT} />
              <ControlButton variant="main" onClick={addSupplier} busy={supBusy} disabled={!supName.trim()}>Add</ControlButton>
            </div>
          ) : (
            <TeklySelect id="po-supplier" value={supplierId} onChange={(e) => setSupplierId(e.target.value)} className={INPUT}>
              <option value="">Select supplier…</option>
              {suppliers.map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}
            </TeklySelect>
          )}
        </div>
        <div><label htmlFor="po-location" className={LABEL}>Location</label>
          <TeklySelect id="po-location" value={locId} onChange={(e) => setLocId(e.target.value)} className={INPUT}>
            {locs.map((l) => <option key={l.id} value={l.id}>{l.name}</option>)}
          </TeklySelect></div>
        <div><span className={LABEL}>Expected</span><DateField value={expected} onChange={setExpected} /></div>
        <label className="flex items-center gap-2 self-end text-sm text-ink-primary sm:h-[34px]">
          <input type="checkbox" checked={onCredit} onChange={(e) => setOnCredit(e.target.checked)} />Buy on credit (adds to the supplier's balance)</label>
      </div>

      <section aria-label="Products" className="border-t border-hairline pt-5">
        <div className="mb-1 flex flex-wrap items-center gap-2">
          <h3 className="mr-auto text-base font-semibold text-ink-primary">Products</h3>
          {canStock && <ControlButton onClick={() => sheetRef.current?.click()} disabled={busy} icon={<M n="upload" c="text-base" />}>Excel or CSV file</ControlButton>}
          {canStock && <ControlButton onClick={() => setPasting((v) => !v)} aria-expanded={pasting} icon={<M n="content_paste" c="text-base" />}>Paste rows</ControlButton>}
          <input ref={sheetRef} type="file" accept=".xlsx,.csv,text/csv" className="hidden" onChange={onSheet} />
        </div>
        <Lines stack>
          <thead><tr className={HEAD}><th>Product</th><th className="w-20 text-right">Qty</th><th className="w-28 text-right">Unit cost</th><th className="w-28 text-right">Total</th><th className="w-10"><span className="sr-only">Remove</span></th></tr></thead>
          <tbody className={BODY}>
            {rows.map((r, i) => (
              <tr key={i}>
                <td>
                  <TeklySelect aria-label={`Product, line ${i + 1}`} value={r.part_id} onChange={(e) => pickPart(i, e.target.value)} className={INPUT}>
                    <option value="">Select product…</option>
                    {pool.map((p) => <option key={p.id} value={p.id}>{p.name}{p.sku ? ` · ${p.sku}` : ""}</option>)}
                  </TeklySelect>
                </td>
                <td data-label="Qty"><input type="number" aria-label={`Quantity, line ${i + 1}`} min={1} value={r.qty} onChange={(e) => setRow(i, { qty: Math.max(1, Number(e.target.value) || 1) })} className={`${INPUT} text-right tabular-nums`} /></td>
                <td data-label="Unit cost"><input type="number" aria-label={`Unit cost, line ${i + 1}`} min={0} value={r.cost ?? ""} placeholder="avg" title="Leave blank to use the product's average cost on receipt; type 0 for a free line" onChange={(e) => { const v = e.target.value; setRow(i, { cost: v === "" ? "" : Math.max(0, Number(v) || 0) }); }} className={`${INPUT} text-right tabular-nums`} /></td>
                <td data-label="Total" className="text-right tabular-nums text-ink-primary">{money((r.qty > 0 ? r.qty : 0) * (r.cost || 0))}</td>
                <td>{rows.length > 1 && <button type="button" aria-label="Remove line" onClick={() => delRow(i)} className="hit44 grid h-8 w-8 place-items-center rounded-md text-ink-tertiary hover:bg-rose-50 hover:text-rose-600"><M n="close" c="text-base" /></button>}</td>
              </tr>
            ))}
          </tbody>
        </Lines>
        <div className="mt-2 flex flex-wrap items-center gap-5">
          <button type="button" onClick={addRow} className={TEXT_BTN}>+ Add line</button>
          {canCreate && <button type="button" onClick={() => setNewProd((v) => !v)} aria-expanded={newProd} className={TEXT_BTN}>{newProd ? "Cancel" : "Add a product to the catalog"}</button>}
        </div>
        {newProd && (
          <div className="mt-3 flex flex-wrap items-end gap-3">
            <div className="min-w-[200px] flex-1"><label htmlFor="po-prod" className={LABEL}>Product name</label>
              <input id="po-prod" autoFocus value={prodName} onChange={(e) => setProdName(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter") addProduct(); }} placeholder="Oil filter" className={INPUT} /></div>
            <div className="w-28"><label htmlFor="po-prod-cost" className={LABEL}>Cost</label>
              <input id="po-prod-cost" type="number" min={0} value={prodCost} onChange={(e) => setProdCost(e.target.value)} className={`${INPUT} text-right tabular-nums`} /></div>
            <ControlButton variant="main" onClick={addProduct} busy={prodBusy} disabled={!prodName.trim()}>Add</ControlButton>
          </div>
        )}
      </section>
      {pasting && <PasteImport onAdd={addImported} onClose={() => setPasting(false)} canCreate={canCreate} />}

      {sheet && (
        <section aria-label="Columns" className="space-y-3 border-t border-hairline pt-5">
          <p className="text-sm text-ink-secondary"><span className="font-medium text-ink-primary">{sheet.name}</span>: {sheet.grid.length} rows. Check the columns{supplierId ? "; they're remembered for this supplier" : ""}.</p>
          <div className="flex gap-2 overflow-x-auto p-0.5">
            {sheet.headers.map((h, c) => (
              <div key={h} className="w-36 shrink-0">
                <TeklySelect aria-label={`Field for ${h}`} value={sheet.map[c]} onChange={(e) => remapSheet(c, e.target.value as PasteField)} className={INPUT}>
                  {FIELD_ORDER.map((f) => <option key={f} value={f}>{FIELD_LABELS[f]}</option>)}
                </TeklySelect>
                <div className="mt-1 truncate px-1 text-xs text-ink-tertiary" title={h}>{h}</div>
              </div>
            ))}
          </div>
          <div className="flex items-center gap-2">
            <ControlButton variant="main" onClick={matchSheet} busy={busy}>{busy ? "Matching…" : "Add matching lines"}</ControlButton>
            <ControlButton onClick={() => setSheet(null)}>Cancel</ControlButton>
          </div>
        </section>
      )}
      {unmatched.length > 0 && (
        <p role="status" className="rounded-md bg-amber-50 px-3 py-2 text-sm text-amber-800">
          {unmatched.length} line{unmatched.length === 1 ? " isn't" : "s aren't"} in your catalog yet: {unmatched.slice(0, 8).join(", ")}{unmatched.length > 8 ? "…" : ""}. {canCreate ? `Add ${unmatched.length === 1 ? "it" : "them"} to the catalog above, or import products first.` : "Ask someone who can add products."}
        </p>
      )}
    </SheetDrawer>
  );
}
