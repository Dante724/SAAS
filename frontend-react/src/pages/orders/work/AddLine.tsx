import { useRef, useState } from "react";
import { api, idempotencyKey } from "../../../api/client";
import BinPicker from "../../../components/BinPicker";
import CatalogPicker, { type CatalogItem } from "../../../components/CatalogPicker";
import ControlButton from "../../../components/ControlButton";
import { M } from "../../../components/Shell";
import UnitSerials from "../../../components/UnitSerials";
import { useMe } from "../../../context/Me";
import { useMedia } from "../../../hooks/useMedia";
import { loadFailed } from "../../../lib/notice";
import { binsChanged, chosen, fitPicks, heldAt, pickedQty, pickProblem, type BinPick, type BinStockRow, type HeldBin } from "../../../lib/stockBins";
import { itemName, type JobItem } from "../jobItems";
import { Choice } from "../jobSheet";
import { rememberOrderVersion } from "../orderVersion";
import CustomLineForm from "./CustomLineForm";

/** The row that adds to the job: search, a custom line, and the by-technician switch. A part kept in
 *  several bins, or with serial numbers, first asks which one goes in. */
export default function AddLine({ orderId, locationId, deviceId, isEstimate, binsOn, items, kit, onKitDone, byTech, onByTech, locked, lockNote, onFlash, onChanged }: {
  orderId: string; locationId?: string; deviceId?: string; isEstimate?: boolean; binsOn: boolean; items?: JobItem[];
  /** The next pick goes inside this kit. */ kit: { id: string; name: string } | null; onKitDone: () => void;
  byTech: boolean; onByTech: () => void; locked?: boolean; lockNote?: string; onFlash: (m: string) => void; onChanged?: () => void;
}) {
  const { can } = useMe();
  const phone = useMedia("(max-width: 639px)");
  const [forItem, setForItem] = useState("");
  const [custom, setCustom] = useState(false);
  const [adding, setAdding] = useState(false);
  // Council M13: one key per item until its add has gone through, so a double click or a retry
  // after a timeout can't add it twice (and take stock twice).
  const addKeys = useRef<Record<string, string>>({});
  // A product waiting for its bins, or for the serial of the unit going in.
  const [taking, setTaking] = useState<{ pick: CatalogItem; held: HeldBin[]; picks: BinPick[]; serialized: boolean; mustName: boolean; serials: string[] } | null>(null);

  // Picking from search adds the line straight away with quantity 1; quantity and discount are
  // changed on the line itself. A product in one bin comes from it; one in several places first asks.
  async function pickItem(pick: CatalogItem) {
    if (adding) return;
    setTaking(null);
    let picks: BinPick[] = [];
    if (binsOn && locationId && pick.kind === "product" && pick.ref_id && !isEstimate) {
      let s: { serialized?: boolean; items: BinStockRow[] } | null = null;
      try { s = await api.get(`/inventory/parts/${pick.ref_id}/stock`); } catch { /* silent: no stock detail, so the server picks the bin */ }
      const held = heldAt(s?.items || [], locationId);
      picks = fitPicks(undefined, held, 1);
      if (pickedQty(picks) < 1) picks = [];      // less than one here: the line is still for 1, and the server says what's short
      let named = 0;      // units here with a recorded serial: stock counted in before serials were on has none
      if (s?.serialized && held.length) {
        try {
          const r = await api.get<{ items: { status: string; location_id?: string | null }[] }>(`/serials?part_id=${encodeURIComponent(pick.ref_id)}&status=in_stock&limit=500`);
          named = (r.items || []).filter((u) => u.status === "in_stock" && (!u.location_id || u.location_id === locationId)).length;
        } catch (e) { loadFailed("serials")(e); }
      }
      if (named || (picks.length && held.length > 1)) {
        setTaking({ pick, held, picks, serialized: named > 0, mustName: named >= held.reduce((n, h) => n + h.available, 0), serials: [] }); return;
      }
    }
    await addLine(pick, picks);
  }
  const takeProblem = !taking ? null : taking.serialized ? (taking.serials.length || !taking.mustName ? null : "Scan or choose the unit first.")
    : taking.picks.length ? pickProblem(taking.held, taking.picks, pickedQty(taking.picks)) : "Enter how many to take.";
  async function addLine(pick: CatalogItem, picks: BinPick[] = [], serial?: string) {
    if (adding) return;
    setAdding(true);
    const into = pick.kind !== "bundle" ? kit : null;
    try {
      const key = (addKeys.current[pick.ref_id] ||= idempotencyKey());
      const r = await api.postOnce<any>(`/orders/${orderId}/lines`, {
        description: pick.name, kind: pick.kind,
        line_type: pick.kind === "service" ? "labour" : "part",
        ref_id: pick.ref_id, qty: pickedQty(picks) || 1, unit_price: pick.price || 0,
        ...(items && forItem ? { order_item_id: forItem } : {}),
        ...(into ? { bundle_group_id: into.id } : {}),
        ...(serial ? { serial_number: serial } : picks.length ? { bins: picks } : {}),
      }, key);
      rememberOrderVersion(orderId, r?.updated_at);   // N6
      delete addKeys.current[pick.ref_id];
      const short = pick.kind === "product" && pick.available != null && pick.available < (pickedQty(picks) || 1);
      const out = !short ? "" : pick.available! <= 0 ? ". It's out of stock: order or transfer it" : `. Only ${pick.available} in stock: order or transfer the rest`;
      onFlash(r?.margin_warning ? `${pick.name} added. ${r.margin_warning}` : `${into ? `Added to ${into.name}` : `${pick.name} added`}${out}`);
      onKitDone(); setTaking(null);
      onChanged?.();
    } catch (e: any) {
      onFlash(e.message || "Could not add line");
      // Someone took from a chosen bin meanwhile: show what the bins hold now, so another can be picked here.
      if (binsChanged(e) && picks.length) try {
        const held = heldAt((await api.get<{ items: BinStockRow[] }>(`/inventory/parts/${pick.ref_id}/stock`)).items || [], locationId);
        setTaking((t) => t && { ...t, held, picks: chosen(t.picks) ? t.picks : fitPicks(undefined, held, pickedQty(t.picks)) });
      } catch { /* silent: the refusal is already on screen */ }
    } finally { setAdding(false); }
  }

  const byTechnician = (
    <ControlButton aria-pressed={byTech} aria-label="By technician" title="Group the lines by technician" onClick={onByTech}
      className={`max-sm:h-11 max-sm:w-11 max-sm:px-0 ${byTech ? "!bg-blue-50 !text-primary" : ""}`} icon={<M n="groups" c={`text-base ${byTech ? "" : "text-ink-tertiary"}`} />}>
      <span className="max-sm:hidden">By technician</span>
    </ControlButton>
  );
  if (locked) return (
    <div className="flex items-center gap-2.5"><p className="min-w-0 flex-1 text-label text-ink-secondary">{lockNote || "This job can't be changed."}</p>{byTechnician}</div>
  );
  const into = kit && (
    <p className="mb-2.5 flex flex-wrap gap-x-3 text-label text-ink-secondary">Adding to {kit.name}
      <button type="button" onClick={onKitDone} className="hit44 font-medium text-primary hover:underline">Add as a separate item</button></p>
  );
  if (taking) return (
    <div className="border-b border-hairline pb-6">
      {into}
      <p className="mb-2 text-sm font-medium text-ink-primary">{taking.pick.name}</p>
      {taking.serialized
        ? <UnitSerials partId={taking.pick.ref_id} need={1} value={taking.serials} label={taking.pick.name} showBins locationId={locationId} onChange={(serials) => setTaking({ ...taking, serials })} />
        : <BinPicker held={taking.held} picks={taking.picks} qty={pickedQty(taking.picks)} label={taking.pick.name} onChange={(picks) => setTaking({ ...taking, picks })} />}
      <div className="mt-4 flex flex-wrap items-center gap-2">
        <ControlButton variant="main" className="max-sm:h-11" disabled={adding || !!takeProblem} onClick={() => addLine(taking.pick, taking.serialized ? [] : taking.picks, taking.serials[0])}>{adding ? "Adding…" : "Add"}</ControlButton>
        <ControlButton className="max-sm:h-11" onClick={() => setTaking(null)}>Cancel</ControlButton>
        {takeProblem && (taking.serialized || !taking.picks.length) && <span className="text-label text-ink-secondary">{takeProblem}</span>}
      </div>
    </div>
  );
  if (custom) return <>{into}<CustomLineForm orderId={orderId} forItem={items ? forItem : ""} kitId={kit?.id} onFlash={onFlash} onClose={() => setCustom(false)} onAdded={() => { setCustom(false); onKitDone(); onChanged?.(); }} /></>;
  return (
    <div>
      {into}
      <div className="flex items-center gap-2.5 max-sm:gap-2">
        <div className="min-w-0 flex-1">
          <CatalogPicker sheet deviceId={deviceId} onPick={pickItem} label="Search services, products and kits" placeholder={phone ? "Search work, parts, kits" : "Search services, products and kits"} />
        </div>
        {(can("can_add_custom_product") || can("can_add_custom_service")) && (
          <ControlButton className="max-sm:h-11" onClick={() => setCustom(true)} aria-label="Custom line" icon={<M n="add" c="text-base text-ink-tertiary" />}>Custom<span className="-ml-0.5 max-sm:hidden">line</span></ControlButton>
        )}
        {byTechnician}
      </div>
      {items && !kit && (
        <div className="mt-2.5 flex items-center gap-1.5 text-label text-ink-tertiary">New lines are for
          <Choice value={forItem} label="Which item new lines are for" onChange={setForItem}>
            <option value="">the whole job</option>{items.map((it) => <option key={it.id} value={it.id}>{itemName(it)}</option>)}
          </Choice></div>
      )}
    </div>
  );
}
