import { useEffect, useRef, useState } from "react";
import TeklySelect from "../../components/TeklySelect";
import { buttonClass } from "../../components/Button";
import Drawer from "../../components/Drawer";
import { M } from "../../components/Shell";
import { api } from "../../api/client";
import DateField from "../../components/DateField";
import { Product, Supplier, money } from "./types";
import PasteImport, { ImportedLine } from "./PasteImport";
import { useMe } from "../../context/Me";
import { loadFailed } from "../../lib/notice";
import { FIELD_LABELS, FIELD_ORDER, fileToGrid, gridToRows, mapByHeader, knownCost, postingCost, type PasteField } from "./pasteMap";
import { theadRowClass } from "../../components/Table";

/** Create a purchase order: supplier + location + line items → POST /inventory/po.
 * This is the entry point that was missing — the toolbar button used to open the
 * product form, so a PO could never actually be raised from the app. */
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
  const { can } = useMe();
  const [pasting, setPasting] = useState(false);       // 13b: paste the supplier's sheet
  const [newProd, setNewProd] = useState(false); const [prodName, setProdName] = useState(""); const [prodCost, setProdCost] = useState(""); const [prodBusy, setProdBusy] = useState(false);
  // lines from a supplier's Excel/CSV: same column mapping as postings, remembered per supplier
  const [sheet, setSheet] = useState<{ name: string; headers: string[]; grid: string[][]; map: PasteField[] } | null>(null);
  const [unmatched, setUnmatched] = useState<string[]>([]);
  const sheetRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    api.get<any>("/suppliers").then((r) => setSuppliers(r.items || r || [])).catch(loadFailed("suppliers"));
    api.get<any>("/staff/locations").then((r) => { const it = r.items || r || []; setLocs(it); if (it[0]) setLocId(it[0].id); }).catch(loadFailed("locations"));
    // self-fetch products if the parent hasn't loaded any yet
    if (!products || products.length === 0) api.get<any>("/catalog/products").then((r) => setPool(r.items || [])).catch(loadFailed("products"));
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
    setRow(i, { part_id: pid, cost: knownCost(p) });
  }

  async function save(draft = false) {
    setErr(null);
    if (!supplierId) return setErr("Pick a supplier");
    if (!locId) return setErr("Pick a location");
    const lines = rows.filter((r) => r.part_id && r.qty > 0).map((r) => ({ part_id: r.part_id, qty_ordered: r.qty, unit_cost: (r.cost === "" || r.cost == null) ? null : Number(r.cost) }));
    if (lines.length === 0) return setErr("Add at least one product line");
    setBusy(true);
    try {
      await api.post("/inventory/po", { supplier_id: supplierId, location_id: locId, on_credit: onCredit, expected_at: expected || null, draft, lines });
      onCreated();
    } catch (e: any) { setErr(e.message || "Couldn't create purchase order"); setBusy(false); }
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
    if (!lines.length) return setErr("No lines with a product and a quantity — check the column mapping.");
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

  const fld = "glass-input h-9 rounded-xl px-3 text-xs w-full";
  const lbl = "block text-xs font-semibold text-ink-tertiary mb-1";

  return (
    <Drawer title="New purchase order" label="New purchase order" onClose={onClose}
      footer={<>
          {/* A refusal sits above the buttons in full width, so it wraps and is never hidden or
              scrolled out of view at the foot of a long form. */}
          {err && <div role="alert" className="w-full flex items-start gap-1.5 rounded-xl border border-rose-200 bg-rose-50 px-3 py-2 text-xs font-semibold text-rose-700">
            <M n="error" c="text-sm mt-px shrink-0" /><span className="min-w-0">{err}</span>
          </div>}
          <button onClick={() => save(false)} disabled={busy} className="hit44 h-9 px-3.5 rounded-xl bg-primary text-white text-xs font-semibold hover:bg-primary-container disabled:opacity-50 flex items-center gap-1.5"><M n="check" c="text-sm" />{busy ? "Creating…" : "Create and order"}</button>
          <button onClick={() => save(true)} disabled={busy} className="hit44 h-9 px-3.5 rounded-xl border border-slate-200 bg-white text-ink-primary text-xs font-semibold hover:bg-slate-50 disabled:opacity-50">Save as draft</button>
          <button onClick={onClose} className={buttonClass("secondary", "md")}>Cancel</button>
          <span className="ml-auto text-sm font-semibold text-ink-primary tabular-nums">Total {money(total)}</span>
      </>}>
          <div className="grid grid-cols-2 gap-3">
            <div>
              <div className="flex items-center justify-between mb-1"><label className={lbl} style={{ margin: 0 }}>Supplier *</label>
                <button type="button" onClick={() => setNewSup((v) => !v)} className="text-xs font-semibold text-primary hover:underline">{newSup ? "Cancel" : "+ New"}</button></div>
              {newSup ? (
                <div className="flex gap-1.5">
                  <input autoFocus value={supName} onChange={(e) => setSupName(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter") addSupplier(); }} placeholder="Supplier name" className={fld} />
                  <button type="button" onClick={addSupplier} disabled={supBusy || !supName.trim()} className={buttonClass("primary", "md")}>Add</button>
                </div>
              ) : (
                <TeklySelect value={supplierId} onChange={(e) => setSupplierId(e.target.value)} className={fld}>
                  <option value="">Select supplier…</option>
                  {suppliers.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
                </TeklySelect>
              )}
            </div>
            <div><label className={lbl}>Location *</label>
              <TeklySelect value={locId} onChange={(e) => setLocId(e.target.value)} className={fld}>
                {locs.map((l) => <option key={l.id} value={l.id}>{l.name}</option>)}
              </TeklySelect></div>
            <div><label className={lbl}>Expected</label>
              <DateField value={expected} onChange={setExpected} /></div>
            <label className="flex items-end gap-2 pb-2 text-sm text-ink-secondary cursor-pointer">
              <input type="checkbox" checked={onCredit} onChange={(e) => setOnCredit(e.target.checked)} />Buy on credit (adds to supplier balance)</label>
          </div>

          <div className="rounded-2xl border border-slate-200/80 overflow-hidden">
            <table className="stack-lines w-full text-left text-xs">
              <thead>
                <tr className={theadRowClass}><th className="py-2.5 px-3">Product</th><th className="py-2.5 px-2 text-right w-20">Qty</th><th className="py-2.5 px-2 text-right w-24">Unit cost</th><th className="py-2.5 px-2 text-right w-24">Total</th><th className="w-8" /></tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {rows.map((r, i) => (
                  <tr key={i}>
                    <td className="py-2 px-3">
                      <TeklySelect value={r.part_id} onChange={(e) => pickPart(i, e.target.value)} className="glass-input h-9 rounded-xl px-2 text-xs w-full">
                        <option value="">Select product…</option>
                        {pool.map((p) => <option key={p.id} value={p.id}>{p.name}{p.sku ? ` · ${p.sku}` : ""}</option>)}
                      </TeklySelect>
                    </td>
                    <td data-label="Qty" className="py-2 px-2"><input type="number" aria-label={`Quantity, line ${i + 1}`} min={1} value={r.qty} onChange={(e) => setRow(i, { qty: Math.max(1, Number(e.target.value) || 1) })} className="glass-input h-9 rounded-xl px-2 text-xs w-full text-right font-mono" /></td>
                    <td data-label="Unit cost" className="py-2 px-2"><input type="number" aria-label={`Unit cost, line ${i + 1}`} min={0} value={r.cost ?? ""} placeholder="avg" title="Leave blank to use the product's average cost on receipt; type 0 for a free line" onChange={(e) => { const v = e.target.value; setRow(i, { cost: v === "" ? "" : Math.max(0, Number(v) || 0) }); }} className="glass-input h-9 rounded-xl px-2 text-xs w-full text-right font-mono" /></td>
                    <td data-label="Total" className="py-2 px-2 text-right tabular-nums text-ink-primary">{money((r.qty > 0 ? r.qty : 0) * (r.cost || 0))}</td>
                    <td className="py-2 px-1 text-center">{rows.length > 1 && <button aria-label="Remove line" onClick={() => delRow(i)} className="text-ink-tertiary hover:text-rose-600"><M n="close" c="text-sm" /></button>}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="flex items-center gap-4 flex-wrap">
            <button onClick={addRow} className="text-xs font-semibold text-primary hover:underline flex items-center gap-1"><M n="add" c="text-sm" />Add line</button>
            <button onClick={() => sheetRef.current?.click()} disabled={busy} className="text-xs font-semibold text-primary hover:underline flex items-center gap-1 disabled:opacity-50"><M n="upload" c="text-sm" />Lines from Excel / CSV</button>
            <input ref={sheetRef} type="file" accept=".xlsx,.csv,text/csv" className="hidden" onChange={onSheet} />
            <button onClick={() => setNewProd((v) => !v)} className="text-xs font-semibold text-primary hover:underline flex items-center gap-1"><M n="add_box" c="text-sm" />{newProd ? "Cancel new product" : "New product"}</button>
            <button onClick={() => setPasting((v) => !v)} className="text-xs font-semibold text-primary hover:underline flex items-center gap-1"><M n="content_paste" c="text-sm" />Paste from Excel</button>
          </div>
          {pasting && <PasteImport onAdd={addImported} onClose={() => setPasting(false)} canCreate={can("can_create_products")} />}
          {newProd && (
            <div className="flex gap-1.5 items-end rounded-xl bg-slate-50/70 border border-slate-200/70 p-2.5">
              <div className="flex-1"><label className={lbl}>New product name</label>
                <input autoFocus value={prodName} onChange={(e) => setProdName(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter") addProduct(); }} placeholder="Oil filter" className={fld} /></div>
              <div className="w-24"><label className={lbl}>Cost</label>
                <input type="number" min={0} value={prodCost} onChange={(e) => setProdCost(e.target.value)} className={`${fld} text-right font-mono`} /></div>
              <button type="button" onClick={addProduct} disabled={prodBusy || !prodName.trim()} className={buttonClass("primary", "md")}>Add</button>
            </div>
          )}

          {sheet && (
            <div className="rounded-xl border border-blue-200 bg-blue-50/50 p-3 space-y-2">
              <p className="text-xs font-semibold text-primary flex items-center gap-1"><M n="tune" c="text-sm" />{sheet.name}: {sheet.grid.length} rows — check the columns{supplierId ? " (remembered for this supplier)" : ""}</p>
              <div className="flex gap-2 overflow-x-auto pb-1">
                {sheet.headers.map((h, c) => (
                  <div key={h} className="shrink-0 w-32">
                    <TeklySelect aria-label={`Field for ${h}`} value={sheet.map[c]} onChange={(e) => remapSheet(c, e.target.value as PasteField)} className="glass-input h-9 rounded-xl px-2 text-xs w-full">
                      {FIELD_ORDER.map((f) => <option key={f} value={f}>{FIELD_LABELS[f]}</option>)}
                    </TeklySelect>
                    <div className="text-xs text-ink-tertiary mt-1 px-1 truncate" title={h}>{h}</div>
                  </div>
                ))}
              </div>
              <div className="flex items-center gap-2">
                <button onClick={matchSheet} disabled={busy} className={buttonClass("primary", "sm")}>{busy ? "Matching…" : "Add matching lines"}</button>
                <button onClick={() => setSheet(null)} className="hit44 px-3 min-h-8 py-1 rounded-xl border border-slate-200 text-ink-secondary text-xs font-semibold">Cancel</button>
              </div>
            </div>
          )}
          {unmatched.length > 0 && (
            <div className="rounded-xl bg-amber-50 border border-amber-200 px-3 py-2 text-xs text-amber-800">
              {unmatched.length} line{unmatched.length === 1 ? " isn't" : "s aren't"} in your catalog yet: {unmatched.slice(0, 8).join(", ")}{unmatched.length > 8 ? "…" : ""}. Add {unmatched.length === 1 ? "it" : "them"} with New product, or import products first.
            </div>
          )}
    </Drawer>
  );
}
