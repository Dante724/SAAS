import { useState } from "react";
import { M } from "../../components/Shell";
import FloatingMenu from "../../components/FloatingMenu";
import ControlButton from "../../components/ControlButton";
import { parseMoneyInput } from "../../lib/moneyInput";
import { readQtyInput, sanitizeQtyKeystroke } from "../../lib/numberField";

// Quantity and discount live on the line, not in an "Add" step: picking from search adds the item
// with quantity 1, and the rare line that needs 2 or a discount is changed here. The line decides
// what opens it (its price, a big target); this is just the small editor, anchored to that price.
// Done saves only what changed.
export const qtyAnchor = (lineId: string) => `[data-qty-anchor="${lineId}"]`;

export default function LineQtyEditor({ lineId, label, qty, discount, canDiscount, onSave, onClose }: {
  lineId: string; label: string; qty: number; discount: number; canDiscount: boolean;
  onSave: (body: { qty?: number; discount?: number; discount_type?: "pct" }) => void;
  onClose: () => void;
}) {
  const [q, setQ] = useState(String(qty));
  const [d, setD] = useState(String(discount || ""));
  function done() {
    const nq = Math.max(1, readQtyInput(q) ?? qty);   // keep decimals: "1.5" stays 1.5, not 15 or 2
    const parsed = d.trim() ? parseMoneyInput(d) : 0;   // "12,5" is 12.5 %, not 125
    const nd = parsed !== null ? Math.min(100, Math.max(0, parsed)) : (discount || 0);   // a typo keeps the old discount
    const body: { qty?: number; discount?: number; discount_type?: "pct" } = {};
    if (nq !== qty) body.qty = nq;
    if (canDiscount && nd !== (discount || 0)) { body.discount = nd; body.discount_type = "pct"; }
    if (Object.keys(body).length) onSave(body);
    onClose();
  }
  const step = (n: number) => setQ(String(Math.max(1, (readQtyInput(q) ?? 1) + n)));
  const stepBtn = "grid h-[34px] w-9 max-sm:h-11 max-sm:w-11 place-items-center rounded-md text-ink-secondary hover:bg-slate-100 hover:text-ink-primary";
  return (
    <FloatingMenu anchorSel={qtyAnchor(lineId)} onClose={onClose} width={248}>
      <form role="dialog" aria-label={`Quantity for ${label}`} className="space-y-3 p-3" onSubmit={(e) => { e.preventDefault(); done(); }}>
        <div className="flex items-center justify-between gap-3">
          <span className="text-label font-medium text-ink-secondary">Quantity</span>
          <span className="flex items-center rounded-md border border-slate-200 bg-white">
            <button type="button" aria-label="Decrease quantity" onClick={() => step(-1)} className={stepBtn}><M n="remove" c="text-base" /></button>
            <input autoFocus inputMode="decimal" value={q} onChange={(e) => setQ(sanitizeQtyKeystroke(e.target.value))} onFocus={(e) => e.target.select()} aria-label="Quantity"
              className="w-9 bg-transparent text-center text-sm font-medium tabular-nums text-ink-primary outline-none" />
            <button type="button" aria-label="Increase quantity" onClick={() => step(1)} className={stepBtn}><M n="add" c="text-base" /></button>
          </span>
        </div>
        {canDiscount && (
          <label className="flex items-center justify-between gap-3">
            <span className="text-label font-medium text-ink-secondary">Discount</span>
            <span className="flex h-[34px] w-[108px] max-sm:h-11 max-sm:w-[124px] items-center rounded-md border border-slate-200 bg-white px-3 focus-within:border-primary/50">
              <input inputMode="decimal" value={d} placeholder="0" onChange={(e) => setD(e.target.value.replace(/[^\d.,]/g, ""))} aria-label="Discount percent"
                className="w-full min-w-0 bg-transparent text-right text-sm font-medium tabular-nums text-ink-primary outline-none" />
              <span className="ml-1 text-xs text-ink-tertiary">%</span>
            </span>
          </label>
        )}
        <ControlButton type="submit" variant="main" className="w-full max-sm:h-11">Done</ControlButton>
      </form>
    </FloatingMenu>
  );
}
