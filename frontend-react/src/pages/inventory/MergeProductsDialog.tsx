import { useEffect, useState } from "react";
import { M } from "../../components/Shell";
import { buttonClass } from "../../components/Button";
import { api } from "../../api/client";

// P2-06: merge 2+ selected products. Pick the one to keep, read what moves (stock per place, job
// and sale lines, PO lines, serials, prices, barcodes) and what differs (the kept product's value
// wins), then confirm. A merge can't be undone, so nothing runs before the preview is on screen.
export type MergePreview = {
  target: { id: string; name: string; sku?: string | null };
  sources: { id: string; name: string; sku?: string | null }[];
  stock: { location_id: string; warehouse_id: string | null; place: string; target_qty: number; moving_qty: number; after_qty: number }[];
  stock_total_before: number; stock_total_after: number;
  moves: Record<string, number>;
  kept_on_source: { closed_po_lines: number };
  barcodes: string[];
  conflicts: { field: string; label: string; kept: any; sources: { id: string; name: string; value: any }[] }[];
  fills: { field: string; value: any; from: string }[];
  blocking: string[];
  can_merge: boolean;
};

const MOVE_LABELS: [string, string, string][] = [
  ["job_lines", "job line", "job lines"], ["sale_lines", "sale line", "sale lines"],
  ["po_lines", "open PO line", "open PO lines"], ["serials", "serial number", "serial numbers"],
  ["batches", "batch", "batches"], ["reservations", "stock hold", "stock holds"],
  ["kit_components", "kit part", "kit parts"], ["prices", "price-list price", "price-list prices"],
  ["barcodes", "barcode", "barcodes"],
];

const FILL_LABEL: Record<string, string> = { sku: "SKU", barcode: "Main barcode", brand: "Brand", category: "Category", code: "Code" };
const qty = (n: number) => (Number.isInteger(n) ? String(n) : n.toFixed(2));
const show = (v: any) => (v === null || v === undefined || v === "" ? "—" : String(v));

export function moveLines(moves: Record<string, number>): string[] {
  return MOVE_LABELS.filter(([k]) => (moves[k] || 0) > 0).map(([k, one, many]) => `${moves[k]} ${moves[k] === 1 ? one : many}`);
}

export default function MergeProductsDialog({ products, onClose, onMerged }: {
  products: { id: string; name: string; sku?: string | null }[];
  onClose: () => void;
  onMerged: (targetName: string, count: number) => void;
}) {
  const [keep, setKeep] = useState(products[0]?.id);
  const [p, setP] = useState<MergePreview | null>(null);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const sources = products.filter((x) => x.id !== keep).map((x) => x.id);

  useEffect(() => {
    let live = true;
    setP(null); setErr("");
    api.post<MergePreview>("/inventory/parts/merge/preview", { target_id: keep, source_ids: sources })
      .then((r) => { if (live) setP(r); })
      .catch((e: any) => { if (live) setErr(e?.message || "Couldn't preview this merge."); });
    return () => { live = false; };
  }, [keep]);

  async function merge() {
    if (!p) return;
    setBusy(true); setErr("");
    try {
      await api.post("/inventory/parts/merge", { target_id: p.target.id, source_ids: p.sources.map((s) => s.id) });
      onMerged(p.target.name, p.sources.length);
    } catch (e: any) { setErr(e?.message || "Merge failed. Nothing was changed."); }
    finally { setBusy(false); }
  }

  const moved = p ? moveLines(p.moves) : [];
  return (
    <div className="fixed inset-0 z-[60] flex items-center justify-center p-4" role="dialog" aria-modal="true" aria-label="Merge products">
      <div className="absolute inset-0 bg-ink-primary/40" aria-hidden="true" onClick={busy ? undefined : onClose} />
      <div className="relative bg-white rounded-2xl shadow-clay-drawer border border-slate-200 w-full max-w-xl max-h-[88vh] flex flex-col">
        <div className="p-5 border-b border-slate-200 flex items-center gap-2">
          <span className="w-9 h-9 rounded-xl bg-amber-50 text-amber-600 grid place-items-center border border-amber-100"><M n="merge" c="text-base" /></span>
          <div><h3 className="text-sm font-bold text-ink-primary">Merge {products.length} products</h3>
            <p className="text-[11px] text-ink-tertiary">Everything moves into the product you keep. The others are archived.</p></div>
        </div>
        <div className="p-5 space-y-4 text-xs overflow-y-auto">
          <fieldset>
            <legend className="text-[11px] font-bold text-ink-tertiary mb-1.5">Keep</legend>
            <div className="space-y-1">
              {products.map((x) => (
                <label key={x.id} className={`flex items-center gap-2 px-2.5 py-1.5 rounded-lg border cursor-pointer ${keep === x.id ? "border-primary/40 bg-primary/5" : "border-slate-200 hover:bg-slate-50"}`}>
                  <input type="radio" name="keep" checked={keep === x.id} onChange={() => setKeep(x.id)} disabled={busy} className="accent-primary" />
                  <span className="font-semibold text-ink-primary">{x.name}</span>
                  {x.sku && <span className="text-ink-tertiary font-mono">{x.sku}</span>}
                </label>
              ))}
            </div>
          </fieldset>

          {!p && !err && <div className="text-ink-tertiary" data-testid="merge-loading">Checking what moves…</div>}
          {p && (<>
            {p.blocking.length > 0 && (
              <div role="alert" data-testid="merge-blocking" className="flex items-start gap-2 p-2.5 rounded-lg bg-rose-50 border border-rose-200 text-rose-800">
                <M n="block" c="text-sm mt-0.5" />
                <div><div className="font-bold mb-0.5">These products can't be merged</div>{p.blocking.map((b, i) => <div key={i}>{b}</div>)}</div>
              </div>
            )}
            <div>
              <div className="text-[11px] font-bold text-ink-tertiary mb-1.5">Stock</div>
              {p.stock.length === 0 ? <div className="text-ink-tertiary">No stock held anywhere.</div> : (
                <table className="w-full text-left" data-testid="merge-stock">
                  <thead><tr className="text-[11px] text-ink-tertiary"><th className="py-1 font-semibold">Place</th><th className="py-1 text-right font-semibold">Kept</th><th className="py-1 text-right font-semibold">Moving in</th><th className="py-1 text-right font-semibold">After</th></tr></thead>
                  <tbody className="divide-y divide-slate-100">
                    {p.stock.map((s) => (
                      <tr key={`${s.location_id}:${s.warehouse_id || ""}`}>
                        <td className="py-1.5 text-ink-secondary">{s.place}</td>
                        <td className="py-1.5 text-right tabular-nums">{qty(s.target_qty)}</td>
                        <td className="py-1.5 text-right tabular-nums text-primary font-semibold">+{qty(s.moving_qty)}</td>
                        <td className="py-1.5 text-right tabular-nums font-bold text-ink-primary">{qty(s.after_qty)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
              <div className="mt-1 text-[11px] text-ink-tertiary">Total on hand stays {qty(p.stock_total_after)}.</div>
            </div>
            <div>
              <div className="text-[11px] font-bold text-ink-tertiary mb-1.5">Also moves</div>
              {moved.length === 0 ? <div className="text-ink-tertiary">Nothing else points at the products being merged in.</div>
                : <div className="grid grid-cols-2 gap-1.5">{moved.map((m) => <div key={m} className="text-ink-secondary">{m}</div>)}</div>}
              {p.barcodes.length > 0 && <div className="mt-1.5 text-[11px] text-ink-tertiary">Old labels keep scanning: {p.barcodes.join(", ")}</div>}
              {p.kept_on_source.closed_po_lines > 0 && <div className="mt-1.5 text-[11px] text-ink-tertiary">{p.kept_on_source.closed_po_lines} lines on received or cancelled POs stay as they are (history).</div>}
            </div>
            {p.conflicts.length > 0 && (
              <div data-testid="merge-conflicts">
                <div className="text-[11px] font-bold text-ink-tertiary mb-1.5">Different values · the kept product's value stays</div>
                <div className="space-y-1">
                  {p.conflicts.map((c) => (
                    <div key={c.field + c.label} className="flex items-start justify-between gap-3 py-0.5">
                      <span className="text-ink-secondary whitespace-nowrap">{c.label}</span>
                      <span className="text-right"><span className="font-semibold text-ink-primary">{show(c.kept)}</span>
                        {c.sources.map((s) => <span key={s.id} className="block text-ink-tertiary">{c.field === "name" ? `${show(s.value)} (not used)` : `${s.name}: ${show(s.value)} (not used)`}</span>)}</span>
                    </div>
                  ))}
                </div>
              </div>
            )}
            {p.fills.length > 0 && (
              <div>
                <div className="text-[11px] font-bold text-ink-tertiary mb-1.5">Blank fields filled</div>
                {p.fills.map((f) => <div key={f.field} className="flex items-center justify-between py-0.5 gap-2"><span className="text-ink-secondary">{FILL_LABEL[f.field] || f.field}</span><span className="font-semibold text-ink-primary truncate">{show(f.value)} <span className="font-normal text-ink-tertiary">from {f.from}</span></span></div>)}
              </div>
            )}
          </>)}
          {err && <p role="alert" className="text-xs font-semibold text-status-overdue-ink">{err}</p>}
          <div className="flex items-start gap-1.5 p-2.5 rounded-lg bg-amber-50 border border-amber-200 text-[11px] text-amber-900"><M n="warning" c="text-sm mt-0.5" /><span>A product merge can't be undone. Check the list above before you merge.</span></div>
        </div>
        <div className="p-4 border-t border-slate-200 flex justify-start gap-2">
          <button onClick={merge} disabled={busy || !p || !p.can_merge} title={p && !p.can_merge ? "These products can't be merged: see the reason above" : undefined} className={buttonClass("primary", "md")}>{busy ? "Merging…" : `Merge into ${p?.target.name ?? "…"}`}</button>
          <button onClick={onClose} disabled={busy} className={buttonClass("secondary", "md")}>Cancel</button>
        </div>
      </div>
    </div>
  );
}
