import { useEffect, useRef, useState } from "react";
import { M } from "../../components/Shell";
import SkeletonRows from "../../components/SkeletonRows";
import { api } from "../../api/client";
import { confirmDialog } from "../../lib/dialog";
import { buttonClass } from "../../components/Button";
import { Badge, type BadgeTone } from "../../components/Card";
import { theadRowClass } from "../../components/Table";
import { fmtServerTime } from "../../lib/serverTime";
import Drawer from "../../components/Drawer";
import { needsPermission } from "../../components/permissionText";

type Line = { id: string; line_id: string; part_id: string; part_name: string; sku?: string | null; uom?: string | null;
  qty: number; qty_received: number | null; serials: string[] };
type Transfer = { id: string; transfer_number: string; status: string; from_location: string | null; to_location: string | null;
  from_location_id: string; to_location_id: string; note?: string | null; lines: Line[];
  events?: { body: string; author?: string | null; at?: string | null }[] };

// The server's order (backend/routers/transfers.py ORDERED): each move goes one step on; cancel
// is allowed until the transfer is completed.
const ORDER = ["draft", "ready", "in_transit", "received", "completed"] as const;
const LABEL: Record<string, [string, BadgeTone]> = {
  draft: ["Draft", "neutral"], ready: ["Ready to send", "info"], in_transit: ["In transit", "warning"],
  received: ["Arrived", "info"], completed: ["Completed", "success"], canceled: ["Canceled", "danger"],
};
const STEP_NAME: Record<string, string> = { draft: "Draft", ready: "Ready", in_transit: "In transit", received: "Arrived", completed: "Completed" };

/** The status the transfer moves to next, or null once it is finished. */
export function nextTransferStep(status: string): string | null {
  const i = ORDER.indexOf(status as (typeof ORDER)[number]);
  return i < 0 || i === ORDER.length - 1 ? null : ORDER[i + 1];
}

/* QA H4 — a stock transfer, step by step: ready (off the shelf at the source), sent, check what
   arrived, complete (lands at the destination), or cancel. Before this, transfers made on the web
   could never leave Draft. */
export default function TransferDrawer({ id, canManage = true, onClose, onChanged }:
  { id: string; canManage?: boolean; onClose: () => void; onChanged: () => void }) {
  const noManage = canManage ? undefined : needsPermission("Manage inventory");
  const [t, setT] = useState<Transfer | null>(null);
  const [busy, setBusy] = useState(false);
  const inFlight = useRef(false);          // a double click lands before the re-render disables the button
  const [err, setErr] = useState<string | null>(null);
  const [counts, setCounts] = useState<Record<string, string>>({});
  const [arrived, setArrived] = useState<Record<string, string[]>>({});

  async function load() {
    const r = await api.get<Transfer>(`/transfers/${id}`);
    setT(r);
    setCounts(Object.fromEntries(r.lines.map((l) => [l.id, String(l.qty_received ?? l.qty)])));
    setArrived(Object.fromEntries(r.lines.filter((l) => l.serials?.length).map((l) => [l.id, [...l.serials]])));
  }
  useEffect(() => { load().catch((e) => setErr(e?.message || "Couldn't load this transfer")); }, [id]); // eslint-disable-line

  async function run(work: () => Promise<unknown>, fail: string) {
    if (inFlight.current || !canManage) return;
    inFlight.current = true; setBusy(true); setErr(null);
    try {
      try { await work(); } catch (e: any) { setErr(e?.message || fail); return; }
      onChanged();                       // it went through: the list and stock refresh whatever happens next
      try { await load(); } catch { setErr("Saved. Couldn't reload this transfer: close it and open it again to see where it is."); }
    } finally { inFlight.current = false; setBusy(false); }
  }
  const move = (status: string, extra: Record<string, string> = {}) =>
    run(() => api.patch(`/transfers/${id}/status`, { status, ...extra }), "Couldn't update the transfer");

  function receive() {
    if (!t) return;
    // An emptied box isn't "none arrived", and a serialized line needs the units that came named.
    const empty = t.lines.find((l) => !l.serials?.length && String(counts[l.id] ?? "").trim() === "");
    if (empty) { setErr(`Enter how many ${empty.part_name} arrived (0 if none).`); return; }
    const unticked = t.lines.find((l) => l.serials?.length && !(arrived[l.id] || []).length);
    if (unticked) { setErr(`Tick each ${unticked.part_name} that arrived. If none of them came, cancel the transfer and make a new one for the rest.`); return; }
    const lines = t.lines.map((l) => l.serials?.length
      ? { line_id: l.id, qty_received: (arrived[l.id] || []).length, serials: arrived[l.id] || [] }
      : { line_id: l.id, qty_received: Math.max(0, Number(counts[l.id]) || 0) });
    return run(() => api.post(`/transfers/${id}/receive`, { lines }), "Couldn't save what arrived");
  }

  async function cancel() {
    if (!t || inFlight.current || !canManage) return;
    const shipped = t.status === "in_transit" || t.status === "received";
    const from = t.from_location || "the source";
    const msg = t.status === "draft" ? `Cancel transfer ${t.transfer_number}? Nothing has moved yet.`
      : shipped ? `Cancel transfer ${t.transfer_number}? The items go back to ${from}.`
        : `Cancel transfer ${t.transfer_number}? The items go back on the shelf at ${from}.`;
    if (!(await confirmDialog(msg, { danger: true, confirmLabel: "Cancel transfer", cancelLabel: "Keep it" }))) return;
    await move("canceled", shipped ? { return_location_id: t.from_location_id } : {});
  }

  const st = t?.status || "";
  const [label, tone] = LABEL[st] || [st, "neutral" as BadgeTone];
  const checking = st === "in_transit" || st === "received";
  const finished = st === "completed" || st === "canceled";
  const to = t?.to_location || "the destination";
  const stepIdx = ORDER.indexOf(st as (typeof ORDER)[number]);
  const toggleSerial = (lineId: string, sn: string) => setArrived((a) => {
    const cur = a[lineId] || [];
    return { ...a, [lineId]: cur.includes(sn) ? cur.filter((x) => x !== sn) : [...cur, sn] };
  });
  const savingLabel = (text: string) => (busy ? "Saving…" : text);

  const footer = t && !finished ? (
    <div className="w-full space-y-2">
      <p className="text-[11px] text-ink-tertiary">
        {st === "draft" ? `Takes the items off the shelf at ${t.from_location || "the source"}.`
          : st === "ready" ? `The items are on their way to ${to}.`
            : st === "received" ? `Adds what arrived to the stock at ${to}.` : `Saves the counts. You complete the transfer next.`}
      </p>
      <div className="flex items-center gap-2 flex-wrap">
        {st === "draft" && <button onClick={() => move("ready")} disabled={busy || !canManage} title={noManage} className={buttonClass("primary", "md")}><M n="inventory_2" c="text-sm" />{savingLabel("Mark ready to send")}</button>}
        {st === "ready" && <button onClick={() => move("in_transit")} disabled={busy || !canManage} title={noManage} className={buttonClass("primary", "md")}><M n="local_shipping" c="text-sm" />{savingLabel("Mark as sent")}</button>}
        {st === "in_transit" && <button onClick={receive} disabled={busy || !canManage} title={noManage} className={buttonClass("primary", "md")}><M n="fact_check" c="text-sm" />{savingLabel("Confirm what arrived")}</button>}
        {st === "received" && <button onClick={() => move("completed")} disabled={busy || !canManage} title={noManage} className={buttonClass("primary", "md")}><M n="check" c="text-sm" />{savingLabel("Complete and add to stock")}</button>}
        {st === "received" && <button onClick={receive} disabled={busy || !canManage} title={noManage} className={buttonClass("secondary", "md")}>Update arrived counts</button>}
        <button onClick={cancel} disabled={busy || !canManage} title={noManage} className="ml-auto px-3 py-2 rounded-lg text-rose-600 hover:bg-rose-50 font-semibold text-xs disabled:opacity-50 disabled:cursor-not-allowed">Cancel transfer</button>
      </div>
    </div>
  ) : st === "completed" ? <div className="text-[11px] text-emerald-700 font-semibold flex items-center gap-1.5"><M n="check_circle" c="text-sm" />Completed. What arrived was added to {to}.</div>
    : st === "canceled" ? <div className="text-[11px] text-rose-600 font-semibold flex items-center gap-1.5"><M n="cancel" c="text-sm" />This transfer was canceled.</div>
      : undefined;

  return (
    <Drawer label={t ? `Transfer ${t.transfer_number}` : "Transfer"} onClose={onClose} footer={footer}
      title={<span className="flex items-center gap-2"><M n="swap_horiz" c="text-xl text-primary" /><span className="font-mono">{t?.transfer_number || "Transfer"}</span>{t && <Badge tone={tone} size="sm">{label}</Badge>}</span>}
      sub={t ? <>{t.from_location || "—"} <M n="arrow_forward" c="text-xs align-middle" /> {t.to_location || "—"}</> : undefined}>
        <div className="space-y-4 text-xs">
          {err && <div role="alert" className="rounded-lg bg-rose-50 border border-rose-200 text-rose-700 text-xs px-3 py-2">{err}</div>}
          {t && st !== "canceled" && (
            <ol className="flex items-center gap-1.5 flex-wrap" aria-label="Steps">
              {ORDER.map((s, i) => (
                <li key={s} className={`px-2 py-0.5 rounded-full text-[11px] font-semibold border ${i < stepIdx ? "bg-emerald-50 text-emerald-700 border-emerald-200/60" : i === stepIdx ? "bg-primary/10 text-primary border-primary/30" : "bg-white text-ink-tertiary border-slate-200"}`}
                  aria-current={i === stepIdx ? "step" : undefined}>{STEP_NAME[s]}</li>
              ))}
            </ol>
          )}
          {t?.note && <div className="text-ink-secondary"><span className="font-semibold text-ink-tertiary text-[11px] block mb-0.5">Note</span>{t.note}</div>}
          {checking && <p className="text-ink-secondary">Count what came in the box. Anything missing is booked as lost when you complete the transfer.</p>}

          <div className="rounded-xl border border-slate-200 overflow-hidden">
            <table className="w-full text-left text-xs">
              <thead><tr className={theadRowClass}>
                <th className="py-2 px-3">Product</th><th className="py-2 px-3 text-right">Sent</th><th className="py-2 px-3 text-right">Arrived</th>
              </tr></thead>
              <tbody className="divide-y divide-slate-100 text-ink-secondary">
                {!t && <SkeletonRows cols={3} />}
                {t?.lines.map((l) => (
                  <tr key={l.id} className="align-top">
                    <td className="py-2 px-3"><span className="font-semibold text-ink-primary">{l.part_name}</span>{l.sku && <span className="ml-1.5 font-mono text-ink-tertiary">{l.sku}</span>}
                      {!checking && l.serials?.length > 0 && <div className="text-[11px] text-ink-tertiary font-mono">{l.serials.join(", ")}</div>}</td>
                    <td className="py-2 px-3 text-right tabular-nums">{l.qty}</td>
                    <td className="py-2 px-3 text-right">
                      {checking && l.serials?.length > 0 ? (
                        <div role="group" aria-label={`Arrived ${l.part_name}`} className="flex flex-col items-end gap-1">
                          {l.serials.map((sn) => (
                            <label key={sn} className="inline-flex items-center gap-1.5 font-mono">
                              <input type="checkbox" checked={(arrived[l.id] || []).includes(sn)} onChange={() => toggleSerial(l.id, sn)} aria-label={sn} />{sn}
                            </label>
                          ))}
                        </div>
                      ) : checking ? (
                        <input type="number" min={0} max={l.qty} value={counts[l.id] ?? ""} onChange={(e) => setCounts((c) => ({ ...c, [l.id]: e.target.value }))}
                          aria-label={`Arrived ${l.part_name}`} className="w-20 bg-white border border-slate-200 rounded-lg text-xs px-2 py-1 text-right" />
                      ) : <span className="tabular-nums">{l.qty_received ?? "—"}</span>}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          {t?.events && t.events.length > 0 && (
            <div>
              <span className="font-semibold text-ink-tertiary text-[11px] block mb-1">History</span>
              <ul className="space-y-1 text-ink-secondary">
                {t.events.map((e, i) => <li key={i}>{e.body}{e.at && <span className="text-ink-tertiary"> · {fmtServerTime(e.at)}</span>}{e.author && <span className="text-ink-tertiary"> · {e.author}</span>}</li>)}
              </ul>
            </div>
          )}
        </div>

    </Drawer>
  );
}
