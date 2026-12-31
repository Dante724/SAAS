import { useRef, useState } from "react";
import { api, idempotencyKey } from "../../../api/client";
import ControlButton from "../../../components/ControlButton";
import { useMe } from "../../../context/Me";
import { INPUT, LABEL, Segments } from "../jobSheet";
import { rememberOrderVersion } from "../orderVersion";

/** A line that isn't in the catalog (yet). */
export default function CustomLineForm({ orderId, forItem, kitId, onFlash, onClose, onAdded }: {
  orderId: string; forItem: string; kitId?: string; onFlash: (m: string) => void; onClose: () => void; onAdded: () => void;
}) {
  const { can } = useMe();
  const canProduct = can("can_add_custom_product"), canService = can("can_add_custom_service");
  const [type, setType] = useState<"product" | "service">(canProduct ? "product" : "service");
  const [name, setName] = useState(""); const [qty, setQty] = useState(1);
  const [price, setPrice] = useState(""); const [cost, setCost] = useState("");
  const [save, setSave] = useState(false); const [sku, setSku] = useState(""); const [barcode, setBarcode] = useState("");
  const [busy, setBusy] = useState(false);
  const lineKey = useRef(idempotencyKey());   // council M13: a retried add lands once
  const canSave = type === "product" ? can("can_create_products") : can("can_edit_labors");
  const canCost = can("can_set_cost_price");
  const keep = save && canSave;
  async function submit() {
    if (!name.trim() || busy) return;
    setBusy(true);
    try {
      const r = await api.postOnce<any>(`/orders/${orderId}/lines`, {
        description: name.trim(), kind: "custom", line_type: type === "product" ? "part" : "labour",
        qty, unit_price: Number(price) || 0, ...(canCost ? { cost_price: Number(cost) || 0 } : {}),
        ...(forItem ? { order_item_id: forItem } : {}),
        // only catalog items can go inside a kit, so a one-off line stays an extra
        ...(kitId && keep ? { bundle_group_id: kitId } : {}),
        ...(keep ? { save_to_catalog: true, catalog_kind: type,
          ...(type === "product" ? { catalog_sku: sku.trim() || null, catalog_barcode: barcode.trim() || null } : {}) } : {}),
      }, lineKey.current);
      rememberOrderVersion(orderId, r?.updated_at);   // N6
      lineKey.current = idempotencyKey();
      onFlash(keep ? `Added and saved to the catalog${r?.margin_warning ? `. ${r.margin_warning}` : ""}` : (r?.margin_warning ? `Added. ${r.margin_warning}` : "Line added"));
      onAdded();
    } catch (e: any) { onFlash(e.message || "Could not add line"); setBusy(false); }
  }
  const num = `${INPUT} text-right tabular-nums`;
  return (
    <form aria-label="Custom line" className="space-y-4 border-b border-hairline pb-6" onSubmit={(e) => { e.preventDefault(); void submit(); }}>
      {canProduct && canService && <Segments label="Item type" value={type} onChange={(v) => setType(v as "product" | "service")} options={[{ v: "product", t: "Part" }, { v: "service", t: "Work" }]} />}
      <div className="grid grid-cols-3 gap-3 sm:flex">
        <label className="min-w-0 flex-1 max-sm:col-span-3"><span className={LABEL}>Name</span><input autoFocus aria-label="Name" value={name} onChange={(e) => setName(e.target.value)} placeholder={type === "product" ? "Ribbon cable 30 cm" : "Water damage clean"} className={INPUT} /></label>
        <label className="sm:w-16"><span className={LABEL}>Qty</span><input type="number" min={1} aria-label="Qty" value={qty} onChange={(e) => setQty(Math.max(1, Number(e.target.value) || 1))} className={num} /></label>
        <label className="sm:w-28"><span className={LABEL}>Price</span><input type="number" min={0} step="any" aria-label="Price" value={price} onChange={(e) => setPrice(e.target.value)} className={num} /></label>
        {canCost && <label className="sm:w-28"><span className={LABEL}>Cost</span><input type="number" min={0} step="any" aria-label="Cost" value={cost} onChange={(e) => setCost(e.target.value)} className={num} /></label>}
      </div>
      {canSave && (
        <label className="flex w-fit cursor-pointer items-center gap-2 text-label text-ink-secondary max-sm:min-h-11">
          <input type="checkbox" checked={save} onChange={(e) => setSave(e.target.checked)} />Save to catalog so it can be picked next time
        </label>
      )}
      {keep && type === "product" && (
        <div className="flex flex-wrap gap-3">
          <label className="w-40"><span className={LABEL}>SKU (optional)</span><input aria-label="SKU" value={sku} onChange={(e) => setSku(e.target.value)} className={INPUT} /></label>
          <label className="w-44"><span className={LABEL}>Barcode (optional)</span><input aria-label="Barcode" value={barcode} onChange={(e) => setBarcode(e.target.value)} className={INPUT} /></label>
        </div>
      )}
      <div className="flex gap-2">
        <ControlButton type="submit" variant="main" className="max-sm:h-11" busy={busy} disabled={!name.trim()}>{busy ? "Adding…" : keep ? "Add and save" : "Add"}</ControlButton>
        <ControlButton className="max-sm:h-11" onClick={onClose}>Cancel</ControlButton>
      </div>
    </form>
  );
}
