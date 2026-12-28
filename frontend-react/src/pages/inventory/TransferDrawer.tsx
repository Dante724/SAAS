import { useEffect, useState } from "react";
import Drawer from "../../components/Drawer";
import Button from "../../components/Button";
import SkeletonRows from "../../components/SkeletonRows";
import { theadRowClass } from "../../components/Table";
import { api } from "../../api/client";
import { useMe } from "../../context/Me";
import { confirmDialog } from "../../lib/dialog";
import { fmtServerTime } from "../../lib/serverTime";
import { BinSelect, LineBins, binsProblem, chosenBefore, type PickedLine } from "../../components/BinPicker";
import { useBinsEnabled, useLocationBins } from "../../hooks/useBins";
import { binsChanged, picksLabel, type BinPick } from "../../lib/stockBins";
import { money } from "./types";

// One stock transfer: what's in the box, where it is, and the next step. The server's steps are
// draft → ready (set aside at the source) → in transit → received (counted at the destination)
// → completed (lands on the destination's shelf). On screen that is two actions:
//   Send     draft → ready → in transit (one click; a transfer left "ready" just sends on)
//   Receive  count what arrived (POST /receive), then complete it so the stock lands.
type Line = { id: string; part_id: string; part_name?: string; sku?: string | null; qty: number;
  qty_received?: number | null; serials?: string[]; unit_cost?: number; line_value?: number;
  bins?: (BinPick & { bin?: string | null })[];   // the bins it is packed from
  to_bin_id?: string | null; to_bin?: string | null };                    // the bin it goes into, when one is set
export type TransferDetail = { id: string; transfer_number?: string; status: string; from_location_id?: string; from_location?: string | null;
  to_location?: string | null; to_location_id?: string; note?: string | null; created_at?: string | null; lines: Line[];
  events?: { body: string; author?: string | null; at?: string | null }[]; total_qty?: number; total_value?: number };

export const TRANSFER_STATUS: Record<string, string> = {
  draft: "Draft", ready: "Packed, not sent", in_transit: "In transit", received: "Arrived, being checked",
  completed: "Received", canceled: "Canceled",
};

/** The one action a transfer offers next, or null when it's finished. */
export function nextTransferAction(status: string): "send" | "receive" | null {
  if (status === "draft" || status === "ready") return "send";
  if (status === "in_transit" || status === "received") return "receive";
  return null;
}

export default function TransferDrawer({ id, onClose, onChanged }: { id: string; onClose: () => void; onChanged: () => void }) {
  const { can } = useMe();
  const mayManage = can("can_manage_inventory");
  const [t, setT] = useState<TransferDetail | null>(null);
  const [loadErr, setLoadErr] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const [done, setDone] = useState("");
  // Receive: how many of each line arrived (typed), and which serials of a serialized line.
  const [arrived, setArrived] = useState<Record<string, string>>({});
  const [gotSerials, setGotSerials] = useState<Record<string, string[]>>({});
  const [into, setInto] = useState<Record<string, string>>({});   // line → the bin it is put in

  // Send refused because of its bins: the draft's lines get the picker, filled from the shelves as they are now.
  const [repick, setRepick] = useState<Record<string, PickedLine | undefined> | null>(null);
  const [reload, setReload] = useState(0);

  const load = () => api.get<TransferDetail>(`/transfers/${id}`).then((r) => {
    setT(r);
    setArrived(Object.fromEntries(r.lines.map((l) => [l.id, String(l.qty_received ?? l.qty)])));
    setInto(Object.fromEntries(r.lines.map((l) => [l.id, l.to_bin_id || ""])));
    setGotSerials(Object.fromEntries(r.lines.filter((l) => l.serials?.length).map((l) => [l.id, [...(l.serials || [])]])));
  }).catch((e: any) => setLoadErr(e?.message || "Couldn't load this transfer"));
  useEffect(() => { load(); }, [id]); // eslint-disable-line react-hooks/exhaustive-deps

  // Send and Receive need "Manage inventory": without it the transfer is read-only and the step
  // isn't offered at all (owner rule, like Orderry: hide what the role can't do).
  const step = t && mayManage ? nextTransferAction(t.status) : null;
  const binsOn = useBinsEnabled();
  const bins = useLocationBins(t?.to_location_id, binsOn && step === "receive");
  const move = (status: string, more = {}) => api.patch<{ status: string }>(`/transfers/${id}/status`, { status, ...more });
  const unnamed = (t?.lines || []).filter((l) => !l.serials?.length);      // a named unit leaves its own bin
  const picking = binsOn && t?.status === "draft" && !!t.from_location_id ? repick : null;

  async function send() {
    if (!t) return;
    const wrong = picking && binsProblem(unnamed.map((l) => ({ name: l.part_name || "this product", bins: picking[l.id] })));
    if (wrong) { setErr(wrong); return; }
    setBusy(true); setErr("");
    try {
      if (t.status === "draft") await move("ready", picking ? {      // set aside at the source
        lines: unnamed.filter((l) => picking[l.id]?.picks.length).map((l) => ({ line_id: l.id, bins: picking[l.id]!.picks })) } : {});
      await move("in_transit");
      setDone("Sent. It's now in transit.");
      onChanged();
    } catch (e: any) {
      setErr(e?.message || "Couldn't send this transfer");
      if (binsChanged(e) && binsOn && t.status === "draft" && t.from_location_id) {
        setRepick((r) => r || Object.fromEntries(unnamed.map((l) => [l.id, chosenBefore(l.part_id, t.from_location_id!, l.bins || [])])));
        setReload((n) => n + 1);
      }
    }
    finally { setBusy(false); load(); }
  }

  const arrivedQty = (l: Line) => (l.serials?.length ? (gotSerials[l.id] || []).length : Number(arrived[l.id]));
  const badQty = t ? t.lines.some((l) => { const n = arrivedQty(l); return !Number.isFinite(n) || n < 0 || n > l.qty; }) : false;

  async function receive() {
    if (!t || badQty) return;
    const short = t.lines.filter((l) => arrivedQty(l) < l.qty);
    if (short.length && !(await confirmDialog(
      `${short.length === 1 ? "1 line arrived" : `${short.length} lines arrived`} short. The missing units are booked as lost in transit.`,
      { title: "Receive with a shortfall?", confirmLabel: "Receive" }))) return;
    setBusy(true); setErr("");
    try {
      await api.post(`/transfers/${id}/receive`, { lines: t.lines.map((l) => ({
        line_id: l.id, qty_received: arrivedQty(l),
        ...(l.serials?.length ? { serials: gotSerials[l.id] || [] } : {}),
        ...(bins.length ? { to_bin_id: into[l.id] || "" } : {}) })) });
      await move("completed");                             // the stock lands at the destination
      setDone(`Received at ${t.to_location || "the destination"}. The stock is on its shelf.`);
      onChanged();
    } catch (e: any) { setErr(e?.message || "Couldn't receive this transfer"); }
    finally { setBusy(false); load(); }
  }

  const receiving = step === "receive";
  const title = t?.transfer_number ? `Transfer ${t.transfer_number}` : "Transfer";
  const footer = t && step ? (
    <>
      {step === "send"
        ? <Button variant="primary" onClick={send} busy={busy}>Send</Button>
        : <Button variant="primary" onClick={receive} busy={busy} disabled={badQty}>Receive</Button>}
      <Button onClick={onClose}>Close</Button>
    </>
  ) : <Button onClick={onClose}>Close</Button>;

  return (
    <Drawer label={title} title={title} onClose={onClose} footer={footer}
      sub={t ? `${t.from_location || "?"} → ${t.to_location || "?"} · ${TRANSFER_STATUS[t.status] || t.status}` : undefined}>
      {loadErr && <p role="alert" className="text-xs text-rose-700">{loadErr}</p>}
      {!t && !loadErr && <table className="w-full"><tbody><SkeletonRows cols={3} /></tbody></table>}
      {t && (
        <>
          {step === "send" && <p className="text-xs text-ink-secondary">Send takes these products off {t.from_location || "the source"}'s shelf; they show as in transit until {t.to_location || "the destination"} receives them.</p>}
          {receiving && <p className="text-xs text-ink-secondary">Check what came out of the box. Receive puts it on {t.to_location || "the destination"}'s shelf; anything missing is booked as lost in transit.</p>}
          {err && <p role="alert" className="rounded-xl border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-700">{err}</p>}
          {done && <p role="status" className="rounded-xl border border-emerald-200 bg-emerald-50 px-3 py-2 text-xs text-emerald-800">{done}</p>}
          <div className="rounded-2xl border border-slate-200/90 overflow-hidden">
            <table className="w-full text-xs">
              <thead><tr className={theadRowClass}>
                <th className="text-left py-2.5 px-3">Product</th>
                <th className="text-right py-2.5 px-3">Sent</th>
                {(receiving || t.status === "completed") && <th className="text-right py-2.5 px-3">Arrived</th>}
              </tr></thead>
              <tbody className="divide-y divide-slate-100">
                {t.lines.map((l) => (
                  <tr key={l.id} className="align-top">
                    <td className="py-2.5 px-3">
                      <div className="font-medium text-ink-primary">{l.part_name || "Product"}</div>
                      {l.sku && <div className="text-xs text-ink-tertiary">{l.sku}</div>}
                      {picking && !l.serials?.length && <LineBins partId={l.part_id} locationId={t.from_location_id!} qty={l.qty} label={l.part_name || "this product"} reload={reload}
                        value={picking[l.id]} onPicked={(v) => setRepick((r) => ({ ...r, [l.id]: v }))} />}
                      {binsOn && !(picking && !l.serials?.length) && !!l.bins?.length && <div className="mt-0.5 text-ink-secondary">From {picksLabel(l.bins.map((b) => ({ ...b, available: b.qty })), l.bins)}</div>}
                      {binsOn && !receiving && l.to_bin && <div className="mt-0.5 text-ink-secondary">Into {l.to_bin}</div>}
                      {receiving && bins.length > 0 && arrivedQty(l) > 0 && (
                        <div className="mt-1.5 flex items-center gap-2">
                          <label htmlFor={`tr-bin-${l.id}`} className="shrink-0 text-ink-secondary">Into bin</label>
                          <div className="min-w-0 max-w-[190px] flex-1"><BinSelect id={`tr-bin-${l.id}`} aria-label={`Bin for ${l.part_name || "this product"}`} bins={bins} value={into[l.id] || ""}
                            onChange={(v) => setInto((m) => ({ ...m, [l.id]: v }))} /></div>
                        </div>
                      )}
                      {!!l.serials?.length && (receiving ? (
                        <fieldset className="mt-1.5 space-y-1">
                          <legend className="sr-only">Units of {l.part_name} that arrived</legend>
                          {l.serials.map((sn) => (
                            <label key={sn} className="flex items-center gap-2 text-xs text-ink-secondary">
                              <input type="checkbox" checked={(gotSerials[l.id] || []).includes(sn)}
                                onChange={(e) => setGotSerials((g) => ({ ...g, [l.id]: e.target.checked ? [...(g[l.id] || []), sn] : (g[l.id] || []).filter((x) => x !== sn) }))} />
                              <span className="font-mono">{sn}</span>
                            </label>
                          ))}
                        </fieldset>
                      ) : <div className="mt-1 text-xs text-ink-tertiary font-mono">{l.serials.join(", ")}</div>)}
                    </td>
                    <td className="py-2.5 px-3 text-right tabular-nums">{l.qty}</td>
                    {receiving && (
                      <td className="py-2.5 px-3 text-right">
                        {l.serials?.length
                          ? <span className="tabular-nums">{arrivedQty(l)}</span>
                          : <input inputMode="decimal" value={arrived[l.id] ?? ""} aria-label={`Arrived: ${l.part_name || "product"}`}
                              aria-invalid={!Number.isFinite(arrivedQty(l)) || arrivedQty(l) < 0 || arrivedQty(l) > l.qty}
                              onChange={(e) => setArrived((a) => ({ ...a, [l.id]: e.target.value.replace(/[^\d.]/g, "") }))}
                              className="glass-input w-16 rounded-lg px-2 py-1 text-right tabular-nums" />}
                      </td>
                    )}
                    {t.status === "completed" && <td className="py-2.5 px-3 text-right tabular-nums">{l.qty_received ?? l.qty}</td>}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {badQty && receiving && <p className="text-xs text-rose-700">Arrived can't be more than was sent.</p>}
          {t.total_value != null && <p className="text-xs text-ink-tertiary">Value at cost: <span className="tabular-nums text-ink-secondary">{money(t.total_value)}</span></p>}
          {t.note && <p className="text-xs text-ink-secondary">{t.note}</p>}
          {!!t.events?.length && (
            <div>
              <h3 className="text-xs font-semibold text-ink-secondary mb-1.5">History</h3>
              <ul className="space-y-1 text-xs text-ink-secondary">
                {t.events.map((e, i) => <li key={i}>{e.body}<span className="text-ink-tertiary">{e.at ? ` · ${fmtServerTime(e.at)}` : ""}{e.author ? ` · ${e.author}` : ""}</span></li>)}
              </ul>
            </div>
          )}
        </>
      )}
    </Drawer>
  );
}
