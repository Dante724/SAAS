import { useEffect, useState, type ReactNode } from "react";
import { api } from "../../../api/client";
import { DeferredWork, MarginNote, ServiceDue, TogetherChips } from "../../../components/sense/Sense";
import { useMe } from "../../../context/Me";
import { useBinsEnabled } from "../../../hooks/useBins";
import { confirmDialog } from "../../../lib/dialog";
import { groupKitLines, type KitSegment } from "../../../lib/kitGroups";
import { loadFailed } from "../../../lib/notice";
import { PlanBanner } from "../../memberships/WOPlan";
import { itemName, type JobItem } from "../jobItems";
import KitGroupHeader from "../KitGroupHeader";
import { rememberOrderVersion } from "../orderVersion";
import RecommendationsPanel from "../RecommendationsPanel";
import { money } from "../types";
import AddLine from "./AddLine";
import { Columns, LineSection } from "./columns";
import { isPart, isPlanFee, type Line } from "./line";
import LineRow from "./LineRow";
import { usePartStates } from "./partState";

const sum = (ls: Line[]) => ls.reduce((s, l) => s + (l.total || 0), 0);
const plural = (n: number, one: string) => `${n} ${one}${n === 1 ? "" : "s"}`;

/** Work & parts: everything done or used on the job, then the total, then what else was recommended. */
export default function ServicesTab({ orderId, locationId, deviceId, lines, total, tax, onFlash, onChanged, isEstimate, emps = [], locked, closed, lockNote, recsLocked, clockFor, onOpenParts, canBuy }: {
  orderId: string; locationId?: string; deviceId?: string; lines?: Line[]; total?: number; tax?: number;
  onFlash: (m: string) => void; onChanged?: () => void; isEstimate?: boolean; emps?: { id: string; name: string }[];
  locked?: boolean; closed?: boolean; lockNote?: string; recsLocked?: boolean;
  /** The clock under a line of work. */ clockFor?: (line: Line) => ReactNode;
  /** Opens the job's parts and purchase orders. */ onOpenParts?: () => void; canBuy?: boolean;
}) {
  const { can } = useMe();
  const prices = can("can_view_item_prices");   // off: the API leaves line prices out
  const all = lines || [];
  const binsOn = useBinsEnabled();
  const states = usePartStates(orderId, lines, !isEstimate);
  const [byTech, setByTech] = useState(false);
  const [kit, setKit] = useState<{ id: string; name: string } | null>(null);
  const [recsVersion, setRecsVersion] = useState(0);   // bumped when a deferred item becomes a draft
  // Several items per job: which item a line is for. Shown only when the shop has it on.
  const [items, setItems] = useState<JobItem[]>([]);
  useEffect(() => { api.get<any>(`/orders/${orderId}/items`).then((r) => setItems(r.enabled ? r.items || [] : [])).catch(loadFailed("job items")); }, [orderId, lines]);
  const several = items.length > 1 ? items : undefined;

  async function patchLine(id: string, body: Record<string, unknown>) {
    try { const r = await api.patch<any>(`/orders/${orderId}/lines/${id}`, body); rememberOrderVersion(orderId, r?.updated_at); onChanged?.(); }
    catch (e: any) { onFlash(e.message || "Could not update line"); }
  }
  async function takePart(l: Line) {
    try {
      const r = await api.post<any>(`/orders/${orderId}/lines/${l.id}/receive-stock`, {});
      onFlash(r?.pending ? `Used what's in stock. ${+Number(r.pending).toFixed(3)} still owed` : `${l.description || "Part"} taken from stock for this job`);
      onChanged?.();
    } catch (e: any) { onFlash(e.message || "Couldn't take it from stock"); }
  }
  // Removing goes through the server, which returns stock for parts, re-spreads a fixed kit price over
  // what's left, and refuses lines already on an invoice. The right is the server's: products need one, all else the other.
  const canRemove = (l: Line) => !locked && !isPlanFee(l) && can(l.kind === "product" ? "can_add_products" : "can_add_services");
  async function removeLine(l: Line) {
    if (!(await confirmDialog(`Remove "${l.description || "this line"}" from the job?${isPart(l) ? " Parts taken from stock go back." : ""}`,
      { title: "Remove line?", confirmLabel: "Remove", danger: true }))) return;
    try { await api.del(`/orders/${orderId}/lines/${l.id}`); onFlash("Line removed"); onChanged?.(); }
    catch (e: any) { onFlash(e.message || "Could not remove the line"); }
  }
  async function removeKit(groupId: string, name: string, count: number) {
    if (!(await confirmDialog(`Remove ${name} and its ${plural(count, "item")} from the job? Parts taken from stock go back.`,
      { title: "Remove kit?", confirmLabel: "Remove kit", danger: true }))) return;
    // One call: the whole kit goes or none of it does (never half a kit with its price re-spread).
    try { await api.del(`/orders/${orderId}/kits/${groupId}`); onFlash(`${name} removed`); }
    catch (e: any) { onFlash(e.message || `Couldn't remove ${name}. Try again.`); }
    finally { onChanged?.(); }
  }

  const row = (l: Line, inKit?: { name: string; fixed: boolean }) => (
    <LineRow key={l.id} line={l} kit={inKit} emps={emps} items={several} bins={binsOn} locked={locked} closed={closed} part={states[l.id]} clock={clockFor?.(l)}
      onPatch={(body) => patchLine(l.id, body)} onRemove={canRemove(l) ? () => removeLine(l) : undefined}
      onOrder={!locked && canBuy ? onOpenParts : undefined} onOpenPO={canBuy ? onOpenParts : undefined}
      onTake={!locked && can("can_add_products") ? () => takePart(l) : undefined} />
  );
  const segments = groupKitLines(all);
  const kits = segments.filter((s): s is Extract<KitSegment<Line>, { type: "kit" }> => s.type === "kit");
  const loose = all.filter((l) => !l.bundle_group_id);
  const work = loose.filter((l) => !isPart(l)), parts = loose.filter(isPart);
  const byPerson = new Map<string, Line[]>();
  if (byTech) all.forEach((l) => { const k = l.technician_id || ""; byPerson.set(k, [...(byPerson.get(k) || []), l]); });
  const people = [...byPerson.entries()].sort(([a], [b]) => Number(!a) - Number(!b));      // nobody's lines last

  const remove = !locked && (all.some(canRemove) || kits.length > 0);
  const longest = Math.max(0, ...(prices ? [total, sum(all), ...kits.map((k) => k.total), ...all.flatMap((l) => [l.total, l.unit_price])].map((n) => money(n).length) : []));
  const recAdded = () => { setRecsVersion((v) => v + 1); onChanged?.(); };

  return (
    <Columns prices={prices} remove={remove} longest={longest}>
      {!isEstimate && <div className="mb-5 empty:hidden"><PlanBanner orderId={orderId} refreshKey={lines?.length} onChanged={onChanged} /></div>}
      <AddLine orderId={orderId} locationId={locationId} deviceId={deviceId} isEstimate={isEstimate} binsOn={binsOn} items={several} kit={kit} onKitDone={() => setKit(null)}
        byTech={byTech} onByTech={() => setByTech((v) => !v)} locked={locked} lockNote={lockNote} onFlash={onFlash} onChanged={onChanged} />
      {!locked && <div className="mt-3 empty:hidden"><TogetherChips orderId={orderId} linesKey={all.map((l) => l.description).join("|")} onFlash={onFlash} onChanged={onChanged} /></div>}

      {all.length === 0 && (
        <div className="mt-7 border-t border-hairline pt-6">
          <h3 className="text-base font-semibold text-ink-primary">No work or parts yet</h3>
          {!locked && <p className="mt-1 text-label text-ink-tertiary">Search above to add a service, a part or a kit.</p>}
        </div>
      )}
      {byTech ? people.map(([id, ls]) => (
        <LineSection key={id || "none"} title={id ? emps.find((e) => e.id === id)?.name || "Unassigned" : "Unassigned"} note={plural(ls.length, "line")}>
          {ls.map((l) => row(l))}
          {prices && <Amount label="Subtotal" value={money(sum(ls))} remove={remove} className="pt-3" />}
        </LineSection>
      )) : <>
        {work.length > 0 && <LineSection title="Work">{work.map((l) => row(l))}</LineSection>}
        {parts.length > 0 && <LineSection title="Parts">{parts.map((l) => row(l))}</LineSection>}
        {kits.length > 0 && <LineSection title="Kits">{kits.map((k) => (
          <KitGroupHeader key={k.groupId} orderId={orderId} groupId={k.groupId} name={k.name} qty={k.qty} mode={k.mode}
            locked={k.locked} total={k.total} count={k.lines.length} closed={locked}
            onChanged={onChanged} onFlash={onFlash} onAddInto={(id) => setKit({ id, name: k.name })}
            onRemove={k.lines.every(canRemove) ? () => removeKit(k.groupId, k.name, k.lines.length) : undefined}>
            {k.lines.map((l) => row(l, { name: k.name, fixed: k.locked != null }))}
          </KitGroupHeader>
        ))}</LineSection>}
      </>}

      {/* No lines yet but a price on the job (agreed at check-in) reads as the quoted price. */}
      {prices && (all.length > 0 || !!total) && (
        <div className="mt-5">
          {all.length > 0 && <Amount label="Subtotal" value={money(sum(all))} remove={remove} />}
          {all.length > 0 && !!tax && <Amount label="Tax included" value={money(tax)} remove={remove} className="mt-2" />}
          <Amount label={all.length ? "Total" : "Quoted price"} value={money(total)} remove={remove} strong className={all.length ? "mt-3" : ""} />
          {!all.length && <p className="mt-1 text-right text-label text-ink-tertiary">Agreed when the job came in. Add services and parts to build the invoice.</p>}
        </div>
      )}
      <div className="mt-4 empty:hidden"><MarginNote orderId={orderId} refreshKey={total} /></div>

      <RecommendationsPanel locked={recsLocked} key={recsVersion} orderId={orderId} items={(several || []).map((it) => ({ id: it.id, name: itemName(it) }))} onFlash={onFlash} onChanged={onChanged} />
      {!recsLocked && <DeferredWork orderId={orderId} onFlash={onFlash} onChanged={recAdded} />}
      {!recsLocked && <ServiceDue orderId={orderId} onFlash={onFlash} onChanged={recAdded} />}
    </Columns>
  );
}

/** One amount under the lines, in the same column as theirs. */
function Amount({ label, value, remove, strong, className = "" }: { label: string; value: string; remove: boolean; strong?: boolean; className?: string }) {
  return (
    <div className={`${remove ? "sm:pr-10" : ""} ${className}`}>
      <div className={`ml-auto flex items-baseline justify-between gap-6 text-sm sm:w-fit sm:min-w-[262px] ${strong ? "border-t border-hairline pt-3" : ""}`}>
        <span className={strong ? "font-semibold text-ink-primary" : "text-ink-secondary"}>{label}</span>
        <span className={`whitespace-nowrap tabular-nums ${strong ? "text-lg font-semibold text-ink-primary" : "text-ink-secondary"}`}>{value}</span>
      </div>
    </div>
  );
}
