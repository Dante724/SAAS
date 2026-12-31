import { useState, type ReactNode } from "react";
import { M } from "../../../components/Shell";
import { useMe } from "../../../context/Me";
import LineQtyEditor from "../LineQtyEditor";
import { itemName, type JobItem } from "../jobItems";
import { Choice } from "../jobSheet";
import { money } from "../types";
import BookedHours from "./BookedHours";
import { useColumns } from "./columns";
import { displayName, isLabour, isPlanFee, type Line } from "./line";
import { partWords, type PartState } from "./partState";
import TechPicker from "./TechPicker";

const TONE = { good: "text-emerald-700", warn: "text-amber-800", plain: "text-ink-secondary" };
const LINK = "hit44 whitespace-nowrap rounded font-medium text-primary hover:underline";

/** One line of the job. `kit`: it sits under its kit, so the kit's name is not repeated and, in a
 *  kit with one fixed price, its own amounts are quiet. */
export default function LineRow({ line: l, kit, emps, items, bins, locked, closed, part, clock, onPatch, onRemove, onOrder, onOpenPO, onTake }: {
  line: Line; kit?: { name: string; fixed: boolean }; emps: { id: string; name: string }[];
  /** The job's items when it has several, to say which one the line is for. */ items?: JobItem[];
  bins?: boolean; locked?: boolean; closed?: boolean; part?: PartState; clock?: ReactNode;
  onPatch: (body: Record<string, unknown>) => void; onRemove?: () => void;
  onOrder?: () => void; onOpenPO?: () => void; onTake?: () => void;
}) {
  const { can } = useMe();
  const { prices, remove, grid, style } = useColumns();
  const [qtyOpen, setQtyOpen] = useState(false);
  const full = l.description || "Item";
  const qty = Number(l.qty ?? 1);
  const onPlan = !!l.membership_id && !isPlanFee(l);
  const discount = Number(l.discount || 0);
  const editable = !locked && !isPlanFee(l) && !l.membership_id;
  const canDiscount = can("can_set_discount") && !kit?.fixed;
  const taggable = !locked && !isPlanFee(l) && !l.bundle_group_id;      // a kit's lines stay with the kit
  const labour = isLabour(l);
  const words = part && partWords(part, qty, !!closed);
  const orders = [...new Set((part?.from || []).flatMap((f) => f.po_number || []))], short = part?.short || 0;
  const quiet = kit?.fixed ? "text-ink-tertiary" : "text-ink-primary";
  const amount = <span className={`tabular-nums ${quiet}`}>{+qty.toFixed(3)}</span>;
  const each = prices && qty !== 1 && <span className="text-ink-tertiary sm:hidden">&nbsp;× {money(l.unit_price)}</span>;
  const tagged = items?.find((it) => it.id === l.order_item_id);

  const notes: ReactNode[] = [];
  if (labour) {
    notes.push(<TechPicker key="tech" line={l} emps={emps} readOnly={locked} onPick={onPatch} />);
    if (!locked || Number(l.booked_hours) > 0) notes.push(<BookedHours key="booked" hours={Number(l.booked_hours || 0)} name={full} readOnly={locked} onSave={(h) => onPatch({ booked_hours: h })} />);
  }
  if (words) notes.push(
    <span key="part" className="inline-flex flex-wrap gap-x-3">
      <span className={TONE[words.tone]}>{words.text}</span>
      {orders.map((no) => onOpenPO ? <button key={no} type="button" onClick={onOpenPO} aria-label={`${no}, the order for ${full}`} className={LINK}>{no}</button> : <span key={no}>{no}</span>)}
      {short > 0 && onOrder && <button type="button" onClick={onOrder} aria-label={`Order ${short < qty ? `${+short.toFixed(3)} × ` : ""}${full}`} className={LINK}>Order it</button>}
      {part!.from?.some((f) => ["shelf", "held", "arrived"].includes(f.state)) && onTake && <button type="button" onClick={onTake} aria-label={`Use ${full} from stock`} className={LINK}>Use from stock</button>}
    </span>);
  if (bins && !!l.bins?.length) notes.push(<span key="bins">From {l.bins.join(", ")}</span>);
  if (onPlan) notes.push(<span key="plan" className="inline-flex items-center gap-1 text-primary"><M n="workspace_premium" c="text-sm" />{discount >= 100 ? "Covered by plan" : `Plan ${discount}% off`}</span>);
  else if (prices && discount > 0) notes.push(<span key="off" className="tabular-nums">{l.discount_type === "pct" || !l.discount_type ? `${discount}% off` : `${money(discount)} off`}</span>);
  if (items) notes.push(taggable
    ? <span key="for" className="max-w-[260px] text-ink-secondary"><Choice value={l.order_item_id || ""} label={`Which item ${full} is for`} onChange={(v) => onPatch({ order_item_id: v })}>
        <option value="">For: whole job</option>{items.map((it) => <option key={it.id} value={it.id}>For: {itemName(it)}</option>)}
      </Choice></span>
    : <span key="for">For: {tagged ? itemName(tagged) : "whole job"}</span>);

  const struck = prices && onPlan && discount > 0;     // the price before the plan, beside the notes under the total
  return (
    <div data-line={l.id} style={style} className={`${grid} items-start gap-y-1 border-b border-hairline py-4 text-sm`}>
      <h4 className="min-w-0 break-words pr-3 font-medium text-ink-primary" title={full}>{displayName(full, kit?.name)}</h4>
      <div className="text-right max-sm:col-start-2 max-sm:row-start-2">
        {editable ? (
          <button type="button" data-qty-anchor={l.id} onClick={() => setQtyOpen(!qtyOpen)} aria-haspopup="dialog" aria-expanded={qtyOpen}
            aria-label={`Change quantity${canDiscount ? " or discount" : ""} for ${full}`} title={canDiscount ? "Change quantity or discount" : "Change quantity"}
            className={`hit44 -my-1.5 -mr-2 inline-flex h-8 min-w-8 items-center justify-end whitespace-nowrap rounded-md px-2 hover:bg-slate-100 ${qtyOpen ? "bg-slate-100" : ""}`}>
            <span className="text-ink-tertiary sm:hidden">Qty&nbsp;</span>{amount}{each}
          </button>
        ) : <span className="whitespace-nowrap"><span className="text-ink-tertiary sm:hidden">Qty </span>{amount}{each}</span>}
        {qtyOpen && (
          <LineQtyEditor lineId={l.id} label={full} qty={qty} discount={discount}
            canDiscount={canDiscount && (l.discount_type || "pct") === "pct"} onSave={onPatch} onClose={() => setQtyOpen(false)} />
        )}
      </div>
      {prices && <>
        <div className={`whitespace-nowrap text-right tabular-nums max-sm:hidden ${kit?.fixed ? "text-ink-tertiary" : "text-ink-secondary"}`}>{money(l.unit_price)}</div>
        <div className="whitespace-nowrap text-right tabular-nums max-sm:col-span-2 max-sm:col-start-2 max-sm:row-start-1">
          <span className={`font-medium ${quiet}`}>{money(l.total)}</span>
          {struck && <s className="block text-label sm:-mb-6 text-ink-tertiary">{money(qty * (l.unit_price ?? 0))}</s>}
        </div>
      </>}
      {remove && (
        <div className="flex justify-end max-sm:col-start-3 max-sm:row-start-2">
          {onRemove && (
            <button type="button" onClick={onRemove} aria-label={`Remove ${full}`} title="Remove from job"
              className="hit44 -my-1.5 grid h-8 w-8 place-items-center rounded-md text-ink-tertiary hover:bg-rose-50 hover:text-rose-600 max-sm:ml-2 max-sm:-mr-2"><M n="delete" c="text-base" /></button>
          )}
        </div>
      )}
      {notes.length > 0 && <div className={`flex min-w-0 flex-wrap items-center gap-x-3.5 gap-y-1 text-label text-ink-secondary max-sm:col-start-1 max-sm:row-start-2 max-sm:pr-3 sm:col-span-full ${struck ? "sm:pr-[calc(var(--money)+40px)]" : "sm:pr-10"}`}>{notes}</div>}
      {clock}
    </div>
  );
}
