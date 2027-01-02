// The form for a transfer between locations (a new one, or a draft being corrected) and for a write-off.
import { useEffect, useRef, useState } from "react";
import { M } from "../../components/Shell";
import Drawer from "../../components/Drawer";
import ControlButton from "../../components/ControlButton";
import TeklySelect from "../../components/TeklySelect";
import UnitSerials, { unnamedUnits } from "../../components/UnitSerials";
import { BinSelect, LineBins, binsProblem, type PickedLine } from "../../components/BinPicker";
import { LoadFailed } from "../../components/Sheet";
import { useBinsEnabled, useLocationBins } from "../../hooks/useBins";
import { api, idempotencyKey } from "../../api/client";
import { useMe } from "../../context/Me";
import { binsChanged } from "../../lib/stockBins";
import { loadFailed } from "../../lib/notice";
import { INPUT, LABEL, SheetSection } from "../orders/jobSheet";
import LeftOut from "./LeftOut";
import type { TransferDetail } from "./TransferDrawer";
import { ProductSelect, useProducts } from "./products";
import { Said, homePlace, saveError } from "./ui";
import type { Product } from "./types";

type StockLine = { key: number; part_id: string; name?: string; qty: string; serials?: string[]; bins?: PickedLine };
let lineKey = 0;      // a line keeps its key when one above it goes, so its bins stay with it
const blankLine = (part_id = ""): StockLine => ({ key: ++lineKey, part_id, qty: "1" });

export default function StockDocForm({ kind, products, preselected = [], leftOut = 0, draft, onClose, onDone }: {
  kind: "transfer" | "write-off"; /** ones the page has already, the ticked ones among them */ products: Product[]; preselected?: string[]; leftOut?: number;
  /** A draft transfer being corrected. */ draft?: TransferDetail; onClose: () => void; onDone: () => void;
}) {
  const { me } = useMe();
  const [locations, setLocations] = useState<{ id: string; name: string }[]>([]);
  const [locsFailed, setLocsFailed] = useState(false);
  const [fromLoc, setFromLoc] = useState(draft?.from_location_id || ""); const [toLoc, setToLoc] = useState(draft?.to_location_id || "");
  const [reason, setReason] = useState(""); const [note, setNote] = useState(draft?.note || "");
  const [lines, setLines] = useState<StockLine[]>(() => draft ? draft.lines.map((l) => ({ ...blankLine(l.part_id), name: l.part_name, qty: String(l.qty), serials: l.serials || [] }))
    : preselected.length ? preselected.map((id) => blankLine(id)) : [blankLine()]);
  const [busy, setBusy] = useState(false); const [err, setErr] = useState<string | null>(null);
  const saveKey = useRef(idempotencyKey());
  const binsOn = useBinsEnabled();
  const intoBins = useLocationBins(toLoc, binsOn && kind === "transfer");
  const [reload, setReload] = useState(0);
  const [intoBin, setIntoBin] = useState(draft?.lines.every((l) => l.to_bin_id === draft.lines[0].to_bin_id) ? draft.lines[0]?.to_bin_id || "" : "");   // "" = the destination's default bin
  // A write-off leaves the location's default warehouse, so only that one's bins are offered.
  const [warehouses, setWarehouses] = useState<{ id: string; location_id?: string; is_default?: boolean }[]>([]);
  useEffect(() => {
    if (binsOn && kind === "write-off") api.get<any>("/settings/warehouses?kind=product").then((r) => setWarehouses(r.items || [])).catch(loadFailed("warehouses"));
  }, [binsOn, kind]);
  const atFrom = warehouses.filter((w) => w.location_id === fromLoc);
  const fromWarehouse = (atFrom.find((w) => w.is_default) || atFrom[0])?.id;

  const loadLocations = () => {
    setLocsFailed(false);
    api.get<any>("/staff/locations").then((r) => {
      const items: { id: string; name: string }[] = r.items || r || [];
      setLocations(items);
      // the branch picked in the header, else this person's own, else the first
      const mine = homePlace(items, me?.location_id);
      setFromLoc((x) => x || mine); setToLoc((x) => x || items.find((l) => l.id !== mine)?.id || "");
    }).catch(() => setLocsFailed(true));
  };
  useEffect(loadLocations, []);   // eslint-disable-line react-hooks/exhaustive-deps

  const transfer = kind === "transfer";
  const title = draft ? `Edit ${draft.transfer_number || "transfer"}` : transfer ? "Transfer stock" : "Write off stock";
  const setLine = (i: number, patch: Partial<StockLine>) => setLines((ls) => ls.map((l, j) => j === i ? { ...l, ...patch } : l));

  // QA F2: a serialized product's line names the IMEI / serial of each unit that moves
  // (a draft's line that already names units is serialized, whether or not its product is loaded)
  const pool = useProducts(products, { stocked: true });
  const isSerialized = (pid: string) => !!pool.get(pid)?.serialized || !!draft?.lines.some((l) => l.part_id === pid && l.serials?.length);
  const nameOf = (pid: string) => pool.get(pid)?.name || lines.find((l) => l.part_id === pid)?.name || "this product";
  const oneLocation = transfer && !locsFailed && locations.length === 1;
  async function save() {
    const chosen = lines.filter((l) => l.part_id);
    const odd = chosen.find((l) => !(Number(l.qty) >= 0) || !l.qty.trim());
    if (odd) { setErr(`Type a quantity for ${nameOf(odd.part_id)}.`); return; }
    const used = chosen.map((l) => ({ ...l, qty: Number(l.qty) })).filter((l) => l.qty > 0);
    const clean = used.map((l) => isSerialized(l.part_id) ? { part_id: l.part_id, qty: l.qty, serialized: true, serials: l.serials || [] }
      : { part_id: l.part_id, qty: l.qty, ...(binsOn && l.bins ? { bins: l.bins.picks } : {}) });
    if (!clean.length) { setErr("Add at least one product line."); return; }
    if (transfer && fromLoc === toLoc) { setErr("Choose two different locations."); return; }
    const wrong = binsOn && binsProblem(used.filter((l) => !isSerialized(l.part_id)).map((l) => ({ name: nameOf(l.part_id), bins: l.bins })));
    if (wrong) { setErr(wrong); return; }
    if (unnamedUnits(clean as any[]).length) { setErr("Scan the IMEI / serial of each serialized unit."); return; }
    const body = clean.map(({ serialized: _s, ...l }: any) => l);
    setBusy(true); setErr(null);
    try {
      if (transfer) {
        const doc = { from_location_id: fromLoc, to_location_id: toLoc, note, lines: body, ...(intoBin ? { to_bin_id: intoBin } : {}) };
        if (draft) await api.put(`/transfers/${draft.id}`, doc);
        else await api.postOnce("/transfers", doc, saveKey.current);          // a retry makes one transfer
      } else {
        // a write-off document takes one line per serialized unit, naming it
        const out: any[] = [];
        for (const l of body) {
          if (!l.serials) { out.push(l); continue; }
          const r = await api.get<{ items: { id: string; serial_number: string; status: string }[] }>(`/serials?part_id=${encodeURIComponent(l.part_id)}&status=in_stock`);
          for (const sn of l.serials) {
            const u = (r.items || []).find((x) => x.serial_number === sn && x.status === "in_stock");
            if (!u) { setErr(`${sn} isn't in stock.`); setBusy(false); return; }
            out.push({ part_id: l.part_id, qty: 1, serialized_item_id: u.id });
          }
        }
        await api.postOnce("/stock-docs/write-offs", { location_id: fromLoc, reason, note, lines: out }, saveKey.current);   // a retry writes off once
      }
      onDone();
    } catch (e: any) { setErr(saveError(e, saveKey, "Couldn't save. Try again.")); setBusy(false); if (binsChanged(e)) setReload((n) => n + 1); }
  }

  const place = (id: string, label: string, value: string, set: (v: string) => void) => (
    <label className="block" htmlFor={id}><span className={LABEL}>{label}</span>
      <TeklySelect id={id} value={value} onChange={(e) => set(e.target.value)} className={INPUT}>{!value && <option value="">Choose a location…</option>}{locations.map((l) => <option key={l.id} value={l.id}>{l.name}</option>)}</TeklySelect></label>
  );
  return (
    <Drawer size="form" title={title} label={title} onClose={onClose}
      sub={transfer ? "Nothing leaves the shelf until you send it." : "These products leave stock. You can undo it later."}
      footer={<>
        <ControlButton variant="main" onClick={save} busy={busy} disabled={oneLocation}>{busy ? "Saving…" : draft ? "Save changes" : transfer ? "Create transfer" : "Write off"}</ControlButton>
        <ControlButton onClick={onClose}>Cancel</ControlButton>
        {oneLocation && <span className="text-label text-ink-tertiary">A transfer needs a second location. Add one in Settings.</span>}
      </>}>
      <div className="form-sheet">
        <Said err={err} list={transfer ? { tab: "transfers", word: "transfers" } : { tab: "write-offs", word: "write-offs" }} />
        {locsFailed && <LoadFailed what="your locations" onRetry={loadLocations} className="mb-4" />}
        <div className="grid grid-cols-2 gap-4 max-sm:grid-cols-1">
          {transfer ? <>
            {place("doc-from", "From location", fromLoc, (v) => { setFromLoc(v); setLines((ls) => ls.map((l) => ({ ...l, serials: [], bins: undefined }))); })}
            {place("doc-to", "To location", toLoc, (v) => { setToLoc(v); setIntoBin(""); })}
            {intoBins.length > 0 && (
              <div className="sm:col-start-2"><label htmlFor="transfer-into-bin" className={LABEL}>Into bin</label>
                <BinSelect id="transfer-into-bin" aria-label="Into bin" bins={intoBins} value={intoBin} onChange={setIntoBin} /></div>
            )}
          </> : <>
            {place("doc-from", "Location", fromLoc, setFromLoc)}
            <label className="block"><span className={LABEL}>Reason</span><input value={reason} maxLength={120} onChange={(e) => setReason(e.target.value)} placeholder="Damaged, lost or expired" className={INPUT} /></label>
          </>}
        </div>
        <SheetSection title="Products">
          <LeftOut n={leftOut} />
          <div className="space-y-2.5">
            {lines.map((l, i) => (
              <div key={l.key}>
                <div className="flex items-center gap-2.5">
                  <ProductSelect pool={pool} label={`Product ${i + 1}`} value={l.part_id} name={l.name} className="glass-input min-w-0 flex-1"
                    onPick={(id) => setLine(i, { part_id: id, name: undefined, serials: [], bins: undefined })} />
                  <input type="number" min={0} aria-label={`Quantity ${i + 1}`} value={l.qty} onChange={(e) => setLine(i, { qty: e.target.value })} className="glass-input w-20 text-right tabular-nums" />
                  <button type="button" aria-label="Remove line" onClick={() => setLines((ls) => ls.filter((_, j) => j !== i))} className="hit44 grid h-[34px] w-[34px] shrink-0 place-items-center rounded-md text-ink-tertiary hover:bg-slate-100 hover:text-rose-600"><M n="delete" c="text-base" /></button>
                </div>
                {l.part_id && isSerialized(l.part_id) && (
                  <UnitSerials partId={l.part_id} need={Math.max(0, Math.floor(Number(l.qty) || 0))} value={l.serials || []}
                    status="in_stock" showBins={binsOn} label={nameOf(l.part_id)} onChange={(v) => setLine(i, { serials: v })} />
                )}
                {binsOn && l.part_id && !isSerialized(l.part_id) && (
                  <LineBins partId={l.part_id} locationId={fromLoc} warehouseId={fromWarehouse} reload={reload} qty={Number(l.qty) || 0} value={l.bins} label={nameOf(l.part_id)}
                    onPicked={(v) => setLine(i, { bins: v })} onQty={(n) => setLine(i, { qty: String(n) })} />
                )}
              </div>
            ))}
          </div>
          <ControlButton className="mt-3" onClick={() => setLines((ls) => [...ls, blankLine()])} icon={<M n="add" c="text-base" />}>Add line</ControlButton>
        </SheetSection>
        <SheetSection title="Note">
          <textarea aria-label="Note" value={note} onChange={(e) => setNote(e.target.value)} rows={2} className={INPUT} />
        </SheetSection>
      </div>
    </Drawer>
  );
}
