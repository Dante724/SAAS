// A write-off or a return to a supplier, opened from its list: what left, why, and how to put it right.
import { useEffect, useState } from "react";
import Drawer from "../../components/Drawer";
import ControlButton from "../../components/ControlButton";
import SkeletonRows from "../../components/SkeletonRows";
import { Badge } from "../../components/Card";
import { LoadFailed } from "../../components/Sheet";
import { useMe } from "../../context/Me";
import { api } from "../../api/client";
import { confirmDialog } from "../../lib/dialog";
import { showDone } from "../../lib/notice";
import { useShopTz } from "../../lib/shopTime";
import { Fact, INPUT, LABEL } from "../orders/jobSheet";
import { Facts, Lines, Said, shopTime } from "./ui";
import { money } from "./types";

type DocLine = { id: string; part_id: string; part_name?: string; serial?: string | null; qty: number; unit_cost?: number | null };
type Doc = { id: string; number?: string; status: string; reason?: string | null; note?: string | null; created_at?: string; created_by?: string | null;
  location_name?: string | null; warehouse_name?: string | null; supplier_name?: string | null; settlement?: string; paid?: boolean; total?: number; total_cost?: number; lines: DocLine[] };

const KIND = {
  "write-off": { path: "write-offs", what: "Write-off", undo: "Undo write-off", ask: "The products go back on the shelf at the cost they left at." },
  return: { path: "returns", what: "Return to supplier", undo: "Undo return", ask: "The products go back on the shelf, and a credit to your balance with the supplier is taken back." },
} as const;

/** The warehouse it came from was deleted since: what the server says, and where the stock can go instead. */
type Gone = { message: string; into: string; into_name: string };
function warehouseGone(e: any): Gone | null {
  try { const d = JSON.parse(e?.body || "")?.detail; return d?.code === "warehouse_deleted" && d.into ? d : null; } catch { return null; }
}
/** Runs a step that puts stock back; if its warehouse is gone, asks before it goes into the location's own one. False: they said no. */
async function putBack(step: (into: string) => Promise<unknown>): Promise<boolean> {
  try { await step(""); return true; }
  catch (e) {
    const g = warehouseGone(e);
    if (!g) throw e;
    if (!(await confirmDialog(g.message, { title: `Put it into ${g.into_name}?`, confirmLabel: `Put into ${g.into_name}` }))) return false;
    await step(`?into=${encodeURIComponent(g.into)}`);
    return true;
  }
}

export default function DocDrawer({ kind, id, onClose, onChanged }: { kind: keyof typeof KIND; id: string; onClose: () => void; onChanged: () => void }) {
  useShopTz();
  const k = KIND[kind], url = `/stock-docs/${k.path}/${id}`;
  const { can } = useMe();
  const [d, setD] = useState<Doc | null>(null);
  const [failed, setFailed] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [f, setF] = useState({ reason: "", note: "" });
  const [qty, setQty] = useState<Record<string, string>>({});
  const take = (r: Doc) => { setD(r); setF({ reason: r.reason || "", note: r.note || "" }); setQty(Object.fromEntries(r.lines.map((l) => [l.id, String(l.qty)]))); };
  const load = () => { setFailed(false); return api.get<Doc>(url).then(take).catch(() => setFailed(true)); };
  useEffect(() => { load(); }, [url]); // eslint-disable-line react-hooks/exhaustive-deps

  const wo = kind === "write-off", undone = d?.status === "reverted";
  const may = can("can_manage_inventory") && !!d && !undone;
  const changed = (l: DocLine) => Number(qty[l.id]) !== l.qty;
  const badQty = !!d?.lines.some((l) => !(Number(qty[l.id]) > 0));
  const words = !!d && ((f.reason !== (d.reason || "")) || (f.note !== (d.note || "")));
  const dirty = words || !!d?.lines.some(changed);

  async function save() {
    if (!d || badQty) return;
    setBusy(true); setErr(null);
    try {
      if (words) await api.patch(url, wo ? f : { note: f.note });
      for (const l of d.lines.filter(changed)) if (!(await putBack((into) => api.patch(`${url}/lines/${l.id}${into}`, { qty: Number(qty[l.id]) })))) return;
      showDone("Saved"); onChanged(); await load();
    } catch (e: any) { setErr(e?.message || "Couldn't save. Try again."); await api.get<Doc>(url).then(setD).catch(() => { /* the message above says it */ }); }
    finally { setBusy(false); }
  }
  async function undo() {
    if (!(await confirmDialog(k.ask, { title: `${k.undo}?`, danger: true, confirmLabel: k.undo }))) return;
    setBusy(true); setErr(null);
    try { if (!(await putBack((into) => api.del(`${url}${into}`)))) { setBusy(false); return; } showDone("Undone. The stock is back."); onChanged(); onClose(); }
    catch (e: any) { setErr(e?.message || "Couldn't undo it. Try again."); setBusy(false); }
  }

  const title = d?.number ? `${k.what} ${d.number}` : k.what;
  const costs = !!d?.lines.some((l) => l.unit_cost != null) && can("can_view_purchase_price");
  return (
    <Drawer size="form" label={title} title={title} onClose={onClose}
      sub={d ? [d.created_at && shopTime(d.created_at), d.created_by].filter(Boolean).join(" · ") : undefined}
      footer={<>
        {may && dirty && <ControlButton variant="main" onClick={save} busy={busy} disabled={badQty}>Save changes</ControlButton>}
        {may && !d?.paid && <ControlButton onClick={undo} disabled={busy} className="!text-rose-600">{k.undo}</ControlButton>}
        <ControlButton onClick={onClose}>{may && dirty ? "Cancel" : "Close"}</ControlButton>
        {may && d?.paid && <span className="text-label text-ink-tertiary">The supplier's refund is paid. Delete that payment first to undo this.</span>}
      </>}>
      <div className="form-sheet">
        <Said err={err} />
        {failed && <LoadFailed what="this document" onRetry={load} />}
        {!d && !failed && <Lines><tbody><SkeletonRows cols={3} /></tbody></Lines>}
        {d && <>
          <Facts>
            <Fact label="From" first>{d.location_name || d.warehouse_name || "—"}</Fact>
            {wo ? <Fact label="Status"><Badge tone={undone ? "neutral" : "success"}>{undone ? "Undone" : "Written off"}</Badge></Fact>
              : <Fact label="Supplier"><span className="truncate">{d.supplier_name || "—"}</span></Fact>}
            {costs && <Fact label={wo ? "Cost" : d.settlement === "cash" ? "Refunded" : "Credited to balance"}>{money(wo ? d.total_cost : d.total)}</Fact>}
          </Facts>
          <Lines>
            <thead><tr className="border-b border-hairline text-ink-tertiary"><th>Product</th><th className="w-28 text-right">Qty</th>{costs && <th className="text-right max-sm:hidden">Unit cost</th>}</tr></thead>
            <tbody className="divide-y divide-[rgb(var(--c-hairline))] text-ink-secondary">
              {d.lines.map((l) => (
                <tr key={l.id}>
                  <td><span className="font-medium text-ink-primary">{l.part_name || "Product"}</span>{l.serial && <span className="block font-mono text-xs text-ink-tertiary">{l.serial}</span>}</td>
                  <td className="text-right tabular-nums">{wo && may && !l.serial
                    ? <input inputMode="decimal" aria-label={`Quantity of ${l.part_name || "product"}`} aria-invalid={!(Number(qty[l.id]) > 0)} value={qty[l.id] ?? ""}
                        onChange={(e) => setQty((q) => ({ ...q, [l.id]: e.target.value.replace(/[^\d.]/g, "") }))} className="glass-input w-20 text-right tabular-nums" />
                    : l.qty}</td>
                  {costs && <td className="text-right tabular-nums max-sm:hidden">{l.unit_cost == null ? <span title="Its cost wasn't known">—</span> : money(l.unit_cost)}</td>}
                </tr>
              ))}
            </tbody>
          </Lines>
          {badQty && <p className="mt-2 text-label text-rose-600">A quantity must be above zero. To take it all back, undo the write-off.</p>}
          <div className="mt-6 space-y-4">
            {wo && <label className="block"><span className={LABEL}>Reason</span><input value={f.reason} readOnly={!may} maxLength={120} onChange={(e) => setF((x) => ({ ...x, reason: e.target.value }))} className={INPUT} /></label>}
            <label className="block"><span className={LABEL}>{wo ? "Note" : "Reason and note"}</span><textarea rows={2} value={f.note} readOnly={!may} maxLength={2000} onChange={(e) => setF((x) => ({ ...x, note: e.target.value }))} className={INPUT} /></label>
            {!wo && may && !d.paid && <p className="text-label text-ink-tertiary">To change what was returned, undo this return and enter it again.</p>}
          </div>
        </>}
      </div>
    </Drawer>
  );
}
