import { useState } from "react";
import TeklySelect from "../../components/TeklySelect";
import { M } from "../../components/Shell";
import { api } from "../../api/client";
import { money } from "./types";
import { analyzePaste, gridToRows, loadRememberedMap, saveRememberedMap, postingCost, initialChoice, needsChoice, isNewChoice, FIELD_LABELS, FIELD_ORDER } from "./pasteMap";
import type { PasteField, PostRow } from "./pasteMap";
import { controlClass } from "../../components/ControlButton";
import { Badge } from "../../components/Card";

/** 13b — paste a supplier's sheet into a purchase order. Same pipeline as stock postings:
 * columns are detected (and fixable), each row is matched to the catalog by SKU / barcode /
 * code / MPN / name, and rows with no match can be created as new products in one go. */
// cost is null when the paste left the price blank — never 0, which would book the goods as free
// (B-01/B6). A deliberate 0 (a free line) stays 0. On receipt a null line takes the last/avg cost or
// is refused.
export type ImportedLine = { part_id: string; name: string; qty: number; cost: number | null; created: boolean };
type Cand = { id: string; name: string; sku?: string };
type Review = PostRow & { match_status: "matched" | "unsure" | "new"; part_id: string | null; part_name?: string | null; sku?: string | null; candidates?: Cand[]; chosen: string; include: boolean };

// A supplier's code is theirs, not our SKU: a new product never takes it as its SKU. A GTIN-looking
// code (8/12/13/14 digits) is the barcode on the box; anything else is kept as the part number.
const GTIN = /^\d{8}$|^\d{12,14}$/;
export function newProductBody(x: { name?: string; code?: string; mpn?: string; product_type?: string; purchase_price?: number | "" }) {
  const code = (x.code || "").trim(), mpn = (x.mpn || "").trim();
  return {
    new_name: (x.name || code || mpn).trim(), new_sku: null,
    new_barcode: GTIN.test(code) ? code : null,
    new_mpn: mpn || (code && !GTIN.test(code) ? code : null),
    product_type: x.product_type || null, cost: Number(x.purchase_price) || 0,
  };
}
// How a matched row was found — shown so a link to an existing product is never silent.
export function matchedBy(r: { code?: string; mpn?: string; sku?: string | null; part_name?: string | null; name?: string }) {
  const low = (v?: string | null) => (v || "").trim().toLowerCase();
  if (r.code && low(r.code) === low(r.sku)) return "same SKU";
  if (r.mpn) return "MPN";
  if (r.code) return "code";
  if (r.name && low(r.name) === low(r.part_name)) return "name";
  return "catalog";
}

export default function PasteImport({ onAdd, onClose, canCreate }: { onAdd: (lines: ImportedLine[]) => void; onClose: () => void; canCreate: boolean }) {
  const [text, setText] = useState("");
  const [grid, setGrid] = useState<string[][] | null>(null);
  const [map, setMap] = useState<PasteField[] | null>(null);
  const [review, setReview] = useState<Review[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  async function match(g: string[][], m: PasteField[]) {
    const rows = gridToRows(g, m).filter((r) => r.qty > 0);
    if (!rows.length) { setErr("Couldn't read any rows from that paste."); setReview(null); return; }
    setBusy(true); setErr(null);
    try {
      const r = await api.post<any>("/inventory/postings/preview", { rows: rows.map((x) => ({
        code: x.code || null, mpn: x.mpn || null, name: x.name || null, qty: Number(x.qty),
        purchase_price: postingCost(x.purchase_price), product_type: x.product_type || null })) });
      // A similar ("unsure") name starts with nothing chosen — never guess the product. Only an exact
      // match chooses itself; a genuinely new name is "__new__".
      setReview((r.rows || []).map((rr: any, i: number) => ({ ...rows[i], ...rr,
        chosen: initialChoice(rr.match_status, rr.part_id), include: true })));
    } catch (e: any) { setErr(e.message || "Couldn't match the rows"); } finally { setBusy(false); }
  }
  function readPaste() {
    const a = analyzePaste(text, loadRememberedMap());
    if (!a.grid.length) { setErr("Paste some rows first."); return; }
    setGrid(a.grid); setMap(a.map); match(a.grid, a.map);
  }
  function remap(col: number, field: PasteField) {
    if (!map || !grid) return;
    const next = map.map((f, c) => (field !== "ignore" && f === field && c !== col ? "ignore" : f)) as PasteField[];
    next[col] = field;
    setMap(next); saveRememberedMap(next); match(grid, next);
  }
  const isNew = (r: Review) => isNewChoice(r.chosen);
  const picked = (review || []).filter((r) => r.include);
  const newCount = picked.filter(isNew).length;
  // A ticked similar-name row must have a product chosen before it can join the order. A row left
  // unticked (include=false) never blocks.
  const needChoice = picked.filter(needsChoice);

  async function add() {
    if (!picked.length) { setErr("Tick at least one row."); return; }
    if (needChoice.length) { setErr(`${needChoice.length} ticked row${needChoice.length === 1 ? " still needs" : "s still need"} a product chosen.`); return; }
    if (newCount && !canCreate) { setErr("Your role can't create products. Untick those rows or pick an existing product."); return; }
    setBusy(true); setErr(null);
    try {
      const r = await api.post<any>("/inventory/import/resolve-products", { rows: picked.map((x) => isNew(x)
        ? newProductBody(x)
        : { part_id: x.chosen }) });
      onAdd((r.rows || []).map((o: any, i: number) => ({ part_id: o.part_id, name: o.name, created: !!o.created,
        qty: Number(picked[i].qty) > 0 ? Number(picked[i].qty) : 1, cost: postingCost(picked[i].purchase_price) })));
    } catch (e: any) { setErr(e.message || "Couldn't add the rows"); setBusy(false); }
  }

  const fld = "glass-input";
  return (
    <div className="space-y-3 border-t border-hairline pt-4">
      <div className="flex items-center justify-between">
        <h3 className="text-base font-semibold text-ink-primary">Paste from Excel</h3>
        <button type="button" aria-label="Close paste" onClick={onClose} className="hit44 grid h-8 w-8 place-items-center rounded-md text-ink-tertiary hover:bg-slate-100"><M n="close" c="text-base" /></button>
      </div>
      {!review && (<>
        <p className="text-sm text-ink-secondary">Paste rows from the supplier's sheet: SKU or barcode, name, quantity, cost. A header row is optional.</p>
        <textarea value={text} onChange={(e) => setText(e.target.value)} rows={4} aria-label="Pasted rows"
          placeholder={"SKU\tName\tQty\tCost\nSCR-IP13\tiPhone 13 screen\t10\t60"} className={`${fld} w-full font-mono`} />
        <div><button type="button" onClick={readPaste} disabled={busy || !text.trim()} className={controlClass("main")}>{busy ? "Matching…" : "Match to catalog"}</button></div>
      </>)}
      {map && grid && review && (
        <div className="flex gap-2 overflow-x-auto pb-1" aria-label="Column mapping">
          {map.map((f, c) => (
            <div key={c} className="shrink-0">
              <TeklySelect value={f} onChange={(e) => remap(c, e.target.value as PasteField)} aria-label={`Column ${c + 1}`} className={`${fld} w-28`}>
                {FIELD_ORDER.map((o) => <option key={o} value={o}>{FIELD_LABELS[o]}</option>)}
              </TeklySelect>
              <div className="text-xs text-ink-tertiary mt-0.5 px-1 truncate w-28" title={grid[0]?.[c] || ""}>{grid[0]?.[c] || "—"}</div>
            </div>
          ))}
        </div>
      )}
      {review && (
        <div className="divide-y divide-[rgb(var(--c-hairline))]">
          {review.map((r, i) => (
            <div key={i} className={`flex items-center gap-2.5 py-2.5 ${r.include ? "" : "opacity-60"}`}>
              <input type="checkbox" checked={r.include} aria-label={`Include ${r.name || r.code}`} onChange={(e) => setReview(review.map((x, j) => j === i ? { ...x, include: e.target.checked } : x))} />
              {(() => {
                const unsure = needsChoice(r);   // similar name, nothing picked yet
                return <Badge tone={isNew(r) ? "info" : unsure ? "warning" : "success"}>{isNew(r) ? "To add" : unsure ? "Not sure" : "Match"}</Badge>;
              })()}
              <div className="flex-1 min-w-0">
                <div className="truncate text-sm font-medium text-ink-primary">{r.name || r.code || r.mpn}</div>
                {r.candidates && r.candidates.length > 0 ? (
                  <TeklySelect value={r.chosen} aria-label={`Product for ${r.name || r.code}`} onChange={(e) => setReview(review.map((x, j) => j === i ? { ...x, chosen: e.target.value } : x))} className={`${fld} mt-1 w-full`}>
                    <option value="">Choose a product</option>
                    {r.candidates.map((c) => <option key={c.id} value={c.id}>{c.name}{c.sku ? ` (${c.sku})` : ""}</option>)}
                    <option value="__new__">Add as a product: {r.name || r.code}</option>
                  </TeklySelect>
                ) : r.match_status === "matched" && r.part_id ? (
                  <TeklySelect value={r.chosen} aria-label={`Product for ${r.name || r.code}`} onChange={(e) => setReview(review.map((x, j) => j === i ? { ...x, chosen: e.target.value } : x))} className={`${fld} mt-1 w-full`}>
                    <option value={r.part_id}>{`${r.part_name || "Existing product"}${r.sku ? ` · our SKU ${r.sku}` : ""}. Matched by ${matchedBy(r)}`}</option>
                    <option value="__new__">Add as a product: {r.name || r.code}</option>
                  </TeklySelect>
                ) : <div className="text-xs text-ink-tertiary truncate">{`Will be added${r.code ? ` · supplier code ${r.code}` : ""}`}</div>}
              </div>
              <span className="text-sm text-ink-secondary tabular-nums">×{r.qty}</span>
              <span className="text-sm text-ink-secondary tabular-nums w-16 text-right">{r.purchase_price === "" || r.purchase_price == null ? <span className="text-ink-tertiary" title="No cost typed: the average cost is used on receipt">avg</span> : money(r.purchase_price)}</span>
            </div>
          ))}
          <div className="flex flex-row-reverse items-center justify-end gap-3 pt-3 max-sm:flex-wrap">
            <span className="text-sm text-ink-secondary">{needChoice.length ? `${needChoice.length} ticked row${needChoice.length === 1 ? " needs" : "s need"} a product chosen.` : newCount > 0 ? `${newCount} new product${newCount === 1 ? "" : "s"} will be added to the catalog.` : "Every row matches the catalog."}</span>
            <div className="flex gap-2">
              <button type="button" onClick={add} disabled={busy || !picked.length || needChoice.length > 0} title={needChoice.length ? "Choose a product for every ticked unsure row first" : undefined} className={controlClass("main")}>{busy ? "Adding…" : `Add ${picked.length} line${picked.length === 1 ? "" : "s"}`}</button>
              <button type="button" onClick={() => { setReview(null); setGrid(null); setMap(null); }} className={controlClass("plain")}>Back</button>
            </div>
          </div>
        </div>
      )}
      {err && <p role="alert" className="text-sm text-rose-700">{err}</p>}
    </div>
  );
}
