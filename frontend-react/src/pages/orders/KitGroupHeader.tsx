import { useEffect, useState, type ReactNode } from "react";
import { api } from "../../api/client";
import { M } from "../../components/Shell";
import FloatingMenu from "../../components/FloatingMenu";
import { useMe } from "../../context/Me";
import { promptDialog } from "../../lib/dialog";
import { KIT_PRINT_LABELS, kitPrintLabel, type KitPrintMode } from "../../lib/kitGroups";
import { money } from "./types";
import { useColumns } from "./work/columns";

// One kit on a job: a header over its lines (expand/collapse), how it prints for the customer on
// this job, and — for a fixed-price kit — its locked price, which a manager can change with a
// reason. Each control is behind its own role permission so a shop can switch it off per role.

let warningCache: Promise<string | null> | null = null;
function printWarning(): Promise<string | null> {
  warningCache ||= api.get<{ warning: string | null }>("/bundles/print-warning").then((r) => r.warning).catch(() => null);
  return warningCache;
}

export default function KitGroupHeader({ orderId, groupId, name, qty, mode, locked, total, count, closed, onChanged, onFlash, onAddInto, onRemove, children }: {
  orderId: string; groupId: string; name: string; qty: number; mode: KitPrintMode; locked: number | null; total: number; count: number;
  closed?: boolean; onChanged?: () => void; onFlash: (m: string) => void; onAddInto?: (groupId: string) => void;
  onRemove?: () => void;   // removes the whole kit from the job (all its lines)
  children: ReactNode;
}) {
  const { can } = useMe();
  const { prices, remove, grid, style } = useColumns();
  const [open, setOpen] = useState(true);
  const [menuOpen, setMenuOpen] = useState(false);
  const [warning, setWarning] = useState<string | null>(null);
  const canPrint = can("can_change_kit_print") && !closed;
  const canPrice = can("can_change_kit_price") && !closed && locked != null;
  useEffect(() => { if (canPrint) printWarning().then(setWarning); }, [canPrint]);

  async function save(body: Record<string, unknown>, done: string) {
    try { await api.patch(`/orders/${orderId}/kits/${groupId}`, body); onFlash(done); onChanged?.(); }
    catch (e: any) { onFlash(e.message || "Could not update the kit"); }
  }
  async function changePrice() {
    const p = await promptDialog(`New price for ${name} on this job`, { title: "Change kit price", defaultValue: String(locked ?? ""), confirmLabel: "Next" });
    if (p == null || p.trim() === "") return;
    const price = Number(p);
    if (!Number.isFinite(price) || price < 0) { onFlash("Enter a price of 0 or more"); return; }
    // Repeat both prices so a slip ("90008000" for "8000") is caught before it's saved.
    const reason = await promptDialog(`${name}: ${money(locked ?? 0)} → ${money(price)}. Why is the price changing? This is saved in the activity log.`,
      { title: "Reason", placeholder: "Price match", confirmLabel: "Save price" });
    if (!reason || reason.trim().length < 3) { onFlash("Add a reason to change the kit price"); return; }
    await save({ price, reason: reason.trim() }, "Kit price changed");
  }

  const canAdd = !!onAddInto && !closed;
  const canDrop = !!onRemove && !closed;
  const hasMenu = canPrint || canPrice || canAdd || canDrop;
  const menuSel = `[data-kit-menu="${groupId}"]`;
  const item = "w-full flex items-center gap-2.5 px-2.5 h-9 max-sm:h-11 rounded-md text-left text-sm hover:bg-slate-50 focus-visible:bg-slate-100 outline-none";
  const pick = (fn: () => void) => () => { setMenuOpen(false); fn(); };
  const sub = [locked != null ? "Fixed price" : "", `${count} ${count === 1 ? "item" : "items"}`, `customer sees ${kitPrintLabel(mode).toLowerCase()}`].filter(Boolean).join(", ");

  return (
    <div data-testid="kit-group" className="border-b border-hairline">
      {/* Same columns as the lines, so the kit's total sits in the amount column and its menu in the remove slot. */}
      <div style={style} className={`${grid} items-start gap-y-1 py-4 text-sm`}>
        <div className="flex min-w-0 items-start gap-2 pr-3">
          <button type="button" onClick={() => setOpen((v) => !v)} aria-expanded={open} aria-label={`${open ? "Hide" : "Show"} what's in ${name}`}
            className="hit44 grid h-5 w-5 shrink-0 place-items-center rounded text-ink-tertiary hover:text-ink-primary">
            <M n={open ? "expand_more" : "chevron_right"} c="text-base" />
          </button>
          <h4 className="min-w-0 break-words font-medium text-ink-primary">{name}</h4>
        </div>
        <div className="text-right tabular-nums text-ink-primary max-sm:hidden">{qty}</div>
        {prices && <>
          <div className="max-sm:hidden" />
          <div className="whitespace-nowrap text-right font-medium tabular-nums text-ink-primary max-sm:col-span-2 max-sm:col-start-2 max-sm:row-start-1">{money(total)}</div>
        </>}
        {remove && <div className="flex justify-end max-sm:col-start-3 max-sm:row-start-2">
          {hasMenu && (
            <button type="button" data-kit-menu={groupId} onClick={() => setMenuOpen((v) => !v)} aria-label={`Kit actions for ${name}`} aria-haspopup="menu" aria-expanded={menuOpen}
              className="hit44 -my-1.5 grid h-8 w-8 place-items-center rounded-md text-ink-tertiary hover:bg-slate-100 hover:text-ink-primary max-sm:-mr-2"><M n="more_horiz" c="text-base" /></button>
          )}
          {menuOpen && (
            <FloatingMenu anchorSel={menuSel} onClose={() => setMenuOpen(false)} width={256}>
              <div className="text-sm">
                {canPrint && <>
                  <div className="px-2.5 pt-1 pb-1.5 text-label text-ink-tertiary">Customer sees</div>
                  {KIT_PRINT_LABELS.map((o) => (
                    <button type="button" key={o.value} role="menuitemradio" aria-checked={mode === o.value} title={o.hint}
                      onClick={pick(() => { if (o.value !== mode) save({ print_mode: o.value }, "Kit print setting saved"); })}
                      className={`${item} ${mode === o.value ? "font-semibold text-ink-primary" : "text-ink-primary"}`}>
                      <span className="truncate">{o.label}</span>{mode === o.value && <M n="check" c="ml-auto text-primary" />}
                    </button>
                  ))}
                </>}
                {(canPrice || canAdd) && (
                  <div className={canPrint ? "mt-1 pt-1 border-t border-hairline" : ""}>
                    {canPrice && <button type="button" role="menuitem" onClick={pick(changePrice)} className={`${item} text-ink-primary`}>Change price</button>}
                    {canAdd && <button type="button" role="menuitem" onClick={pick(() => onAddInto!(groupId))} className={`${item} text-ink-primary`}>Add to kit</button>}
                  </div>
                )}
                {canDrop && (
                  <div className={canPrint || canPrice || canAdd ? "mt-1 pt-1 border-t border-hairline" : ""}>
                    <button type="button" role="menuitem" onClick={pick(onRemove!)} className={`${item} text-rose-600 hover:bg-rose-50`}>Remove kit</button>
                  </div>
                )}
              </div>
            </FloatingMenu>
          )}
        </div>}
        <p className="min-w-0 pl-7 text-label text-ink-secondary max-sm:col-span-2 max-sm:col-start-1 max-sm:row-start-2 sm:col-span-full" title={locked != null ? "The customer's price for this kit stays the same when its parts change." : undefined}>
          {qty > 1 && <span className="sm:hidden">{qty} kits. </span>}{sub}</p>
      </div>
      {canPrint && warning && mode !== "itemized" && (
        <p role="note" className="flex items-start gap-1.5 pb-3 pl-7 text-label text-amber-800"><M n="info" c="mt-0.5 shrink-0 text-sm" />{warning}</p>
      )}
      {/* What's in it is indented, so its names line up with the kit's name. */}
      {open && <div className="border-t border-hairline pl-7 [&>*:last-child]:border-b-0">{children}</div>}
    </div>
  );
}
