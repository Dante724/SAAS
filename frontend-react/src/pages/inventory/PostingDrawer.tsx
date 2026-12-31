import { useEffect, useState } from "react";
import { api } from "../../api/client";
import Button from "../../components/Button";
import Drawer from "../../components/Drawer";
import SkeletonRows from "../../components/SkeletonRows";
import { theadRowClass } from "../../components/Table";
import { confirmDialog } from "../../lib/dialog";
import { fmtServerTime } from "../../lib/serverTime";
import { money } from "./types";

type Posting = { id: string; number: string; status: "posted" | "deleted"; note?: string | null; at?: string | null; supplier?: string | null;
  warehouse?: string | null; created_by?: string | null; total: number | null; used: string[];
  lines: { id: string; part_name: string; qty: number; unit_cost: number | null }[] };

/** One delivery as it was typed in. A mistyped one can be undone until some of it is used. */
export default function PostingDrawer({ id, onClose, onChanged }: { id: string; onClose: () => void; onChanged: () => void }) {
  const [p, setP] = useState<Posting | null>(null);
  const [err, setErr] = useState("");
  const [done, setDone] = useState("");
  const [busy, setBusy] = useState(false);
  const load = () => api.get<Posting>(`/inventory/postings/${id}`).then(setP).catch((e: any) => setErr(e?.message || "Couldn't load this stock posting"));
  useEffect(() => { load(); }, [id]); // eslint-disable-line react-hooks/exhaustive-deps

  const undone = p?.status === "deleted";
  const used = p?.used || [];
  async function undo() {
    if (!p || !(await confirmDialog(
      `The stock comes off the shelf${p.supplier ? ` and you no longer owe ${p.supplier} for it` : ""}. Then post it again with the right numbers.`,
      { title: `Undo ${p.number}?`, confirmLabel: "Undo posting", danger: true }))) return;
    setBusy(true); setErr("");
    try {
      const r = await api.del<{ check_prices: string[] }>(`/inventory/postings/${id}`);
      setDone(`Undone.${r?.check_prices?.length ? ` This posting also set the selling price of ${r.check_prices.join(", ")}. Check it.` : ""}`);
      onChanged();
    } catch (e: any) { setErr(e?.message || "Couldn't undo this stock posting"); }
    finally { setBusy(false); load(); }
  }

  const title = p ? `Stock posting ${p.number}` : "Stock posting";
  return (
    <Drawer label={title} title={title} onClose={onClose}
      sub={p ? [p.supplier, p.warehouse, p.at ? fmtServerTime(p.at) : null, undone ? "Undone" : null].filter(Boolean).join(" · ") : undefined}
      footer={<>
        {p && !undone && !used.length && <Button variant="danger" onClick={undo} busy={busy}>Undo posting</Button>}
        <Button onClick={onClose}>Close</Button>
      </>}>
      {err && <p role="alert" className="rounded-xl border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-700">{err}</p>}
      {done && <p role="status" className="rounded-xl border border-emerald-200 bg-emerald-50 px-3 py-2 text-xs text-emerald-800">{done}</p>}
      {!p && !err && <table className="w-full"><tbody><SkeletonRows cols={3} /></tbody></table>}
      {p && (
        <>
          <div className="rounded-2xl border border-slate-200/90 overflow-hidden">
            <table className="w-full text-xs">
              <thead><tr className={theadRowClass}>
                <th className="text-left py-2.5 px-3">Product</th>
                <th className="text-right py-2.5 px-3">Qty</th>
                {p.total != null && <th className="text-right py-2.5 px-3">Cost each</th>}
              </tr></thead>
              <tbody className="divide-y divide-slate-100">
                {p.lines.map((l) => (
                  <tr key={l.id}>
                    <td className="py-2.5 px-3 font-medium text-ink-primary">{l.part_name}</td>
                    <td className="py-2.5 px-3 text-right tabular-nums">{l.qty}</td>
                    {p.total != null && <td className="py-2.5 px-3 text-right tabular-nums">{money(l.unit_cost ?? 0)}</td>}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {p.total != null && <p className="text-xs text-ink-tertiary">Total: <span className="tabular-nums text-ink-secondary">{money(p.total)}</span></p>}
          {p.note && <p className="text-xs text-ink-secondary">{p.note}</p>}
          {p.created_by && <p className="text-xs text-ink-tertiary">Posted by {p.created_by}</p>}
          {!!used.length && !undone && <p className="text-xs text-ink-secondary">This can't be undone: some of {used.join(", ")} was already used, sold or moved. Correct what is left with a write-off or a stock take.</p>}
        </>
      )}
    </Drawer>
  );
}
