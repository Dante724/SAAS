import { useEffect, useState } from "react";
import { api } from "../../api/client";
import ControlButton from "../../components/ControlButton";
import { BODY, HEAD } from "../../components/Sheet";
import { Badge } from "../../components/Card";
import { Fact } from "../orders/jobSheet";
import { confirmDialog } from "../../lib/dialog";
import { fmtServerTime } from "../../lib/serverTime";
import { Facts, Lines, Said, SheetDrawer } from "./ui";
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
    <SheetDrawer label={title} title={<span className="flex items-center gap-2">{title}{undone && <Badge>Undone</Badge>}</span>} onClose={onClose}
      footer={<>
        <ControlButton onClick={onClose}>Close</ControlButton>
        {p && !undone && !used.length && <ControlButton onClick={undo} busy={busy} className="!text-rose-700">Undo posting</ControlButton>}
      </>}>
      <Said err={err} done={done} />
      {!p && !err && <p role="status" className="text-sm text-ink-tertiary">Loading…</p>}
      {p && (<>
        <Facts>
          <Fact label="Posted" first>{p.at ? fmtServerTime(p.at, { month: "short", day: "numeric", year: "numeric" }) : ""}</Fact>
          <Fact label="Supplier">{p.supplier || "None"}</Fact>
          <Fact label="Posted by">{p.created_by || "—"}</Fact>
        </Facts>
        <Lines>
          <thead><tr className={HEAD}><th>Product</th><th className="text-right">Qty</th>{p.total != null && <th className="text-right">Cost each</th>}</tr></thead>
          <tbody className={BODY}>
            {p.lines.map((l) => (
              <tr key={l.id}>
                <td className="font-medium text-ink-primary">{l.part_name}</td>
                <td className="text-right tabular-nums">{l.qty}</td>
                {p.total != null && <td className="text-right tabular-nums">{money(l.unit_cost ?? 0)}</td>}
              </tr>
            ))}
          </tbody>
        </Lines>
        {p.total != null && <p className="flex justify-between border-t border-hairline pt-3 text-sm font-medium text-ink-primary"><span>Total</span><span className="tabular-nums">{money(p.total)}</span></p>}
        {p.note && <p className="text-sm text-ink-secondary">{p.note}</p>}
        {!!used.length && !undone && <p className="text-sm text-ink-secondary">This can't be undone: some of {used.join(", ")} was already used, sold or moved. Correct what is left with a write-off or a stock take.</p>}
      </>)}
    </SheetDrawer>
  );
}
