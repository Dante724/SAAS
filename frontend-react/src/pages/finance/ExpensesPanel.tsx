import Tabs from "../../components/Tabs";
import { useEffect, useState } from "react";
import { Paperclip } from "lucide-react";
import Drawer from "../../components/Drawer";
import Button from "../../components/Button";
import AttachmentsPanel from "../../components/AttachmentsPanel";
import SkeletonRows from "../../components/SkeletonRows";
import { Badge } from "../../components/Card";
import { theadRowClass } from "../../components/Table";
import { api } from "../../api/client";
import { useMe } from "../../context/Me";
import { money } from "../orders/types";
import { fmtDay } from "../../lib/serverTime";
import { clickable } from "../../lib/clickable";
import { needsPermission } from "../../components/permissionText";
import TransactionDrawer from "../cash/TransactionDrawer";
import type { Attachment } from "../../lib/attachments";

type Expense = { id: string; description?: string; category?: string | null; amount?: number; expense_date?: string | null; recorded_by?: string | null; attachment_count: number };
type ExpenseDetail = Expense & { attachments: Attachment[]; remove_blocked_reason?: string | null };
export type Missing = { kind: "expense" | "transaction"; id: string; description?: string | null; category?: string | null; amount: number; date?: string | null; account?: string | null };
type View = "all" | "missing";


/** P2-10: expense records with their receipts, and the money paid out that still has no receipt. */
export default function ExpensesPanel() {
  const { can } = useMe();
  const [view, setView] = useState<View>("all");
  const [rows, setRows] = useState<Expense[] | null>(null);
  const [missing, setMissing] = useState<Missing[] | null>(null);
  const [open, setOpen] = useState<{ kind: "expense" | "transaction"; id: string } | null>(null);

  const load = () => {
    api.get<{ items: Expense[] }>("/finance/expenses?limit=200").then((r) => setRows(r.items || [])).catch(() => setRows([]));
    api.get<{ items: Missing[] }>("/finance/missing-receipts?limit=200").then((r) => setMissing(r.items || [])).catch(() => setMissing([]));
  };
  useEffect(load, []);

  return (
    <div className="space-y-3">
      <Tabs label="Which expenses" look="chips" value={view} onChange={setView}
        tabs={[{ id: "all", label: "All expenses" }, { id: "missing", label: "Missing receipts", count: missing?.length || null }]} />

      <div className="bg-white rounded-2xl border border-slate-200/90 shadow-clay-card overflow-x-auto">
        {view === "all" ? (
          <table className="w-full text-left text-xs">
            <thead><tr className={theadRowClass}><th className="py-3 px-4">Date</th><th className="py-3 px-4">What for</th><th className="py-3 px-4">Category</th><th className="py-3 px-4 text-right">Amount</th><th className="py-3 px-4">Receipt</th></tr></thead>
            <tbody className="divide-y divide-slate-100 text-ink-secondary">
              {!rows && <SkeletonRows cols={5} />}
              {rows?.length === 0 && <tr><td colSpan={5} className="py-12 text-center text-ink-tertiary">No expenses recorded yet.</td></tr>}
              {rows?.map((e) => (
                <tr key={e.id} {...clickable(() => setOpen({ kind: "expense", id: e.id }))} className="hover:bg-blue-50/30 cursor-pointer">
                  <td className="py-2.5 px-4 whitespace-nowrap">{fmtDay(e.expense_date) || "—"}</td>
                  <td className="py-2.5 px-4 font-semibold text-ink-primary">{e.description || "—"}</td>
                  <td className="py-2.5 px-4">{e.category || "—"}</td>
                  <td className="py-2.5 px-4 text-right tabular-nums font-semibold text-ink-primary">{money(e.amount, undefined, true)}</td>
                  <td className="py-2.5 px-4">{e.attachment_count ? <span className="inline-flex items-center gap-1 text-ink-secondary"><Paperclip size={13} aria-hidden />{e.attachment_count}</span> : <Badge tone="warning" size="sm">Missing</Badge>}</td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : (
          <table className="w-full text-left text-xs">
            <thead><tr className={theadRowClass}><th className="py-3 px-4">Date</th><th className="py-3 px-4">What for</th><th className="py-3 px-4">Paid from</th><th className="py-3 px-4 text-right">Amount</th><th className="py-3 px-4"></th></tr></thead>
            <tbody className="divide-y divide-slate-100 text-ink-secondary">
              {!missing && <SkeletonRows cols={5} />}
              {missing?.length === 0 && <tr><td colSpan={5} className="py-12 text-center text-ink-tertiary">Every expense has its receipt. Nice.</td></tr>}
              {missing?.map((m) => (
                <tr key={`${m.kind}-${m.id}`} className="hover:bg-blue-50/30">
                  <td className="py-2.5 px-4 whitespace-nowrap">{fmtDay(m.date) || "—"}</td>
                  <td className="py-2.5 px-4 font-semibold text-ink-primary">{m.description || "—"}</td>
                  <td className="py-2.5 px-4">{m.kind === "transaction" ? m.account || "Cashbox" : "Business expense"}</td>
                  <td className="py-2.5 px-4 text-right tabular-nums font-semibold text-ink-primary">{money(m.amount, undefined, true)}</td>
                  <td className="py-2.5 px-4 text-right"><Button size="sm" variant="secondary" icon={<Paperclip size={13} aria-hidden />} onClick={() => setOpen({ kind: m.kind, id: m.id })}>Add receipt</Button></td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>

      {open?.kind === "expense" && <ExpenseDrawer id={open.id} canAdd={can("can_create_expenses")} onClose={() => { setOpen(null); load(); }} />}
      {open?.kind === "transaction" && <TransactionDrawer txnId={open.id} onClose={() => { setOpen(null); load(); }} />}
    </div>
  );
}

function ExpenseDrawer({ id, canAdd, onClose }: { id: string; canAdd: boolean; onClose: () => void }) {
  const [e, setE] = useState<ExpenseDetail | null>(null);
  useEffect(() => { api.get<ExpenseDetail>(`/finance/expenses/${id}`).then(setE).catch(() => setE(null)); }, [id]);
  return (
    <Drawer label="Expense" title={e ? e.description || "Expense" : "Expense"} size="sm"
      sub={e ? `${money(e.amount, undefined, true)} · ${fmtDay(e.expense_date) || "—"}${e.category ? ` · ${e.category}` : ""}` : undefined}
      onClose={onClose} footer={<Button variant="secondary" onClick={onClose}>Close</Button>}>
      {!e && <div className="h-40 rounded-xl bg-slate-50 animate-pulse" />}
      {e && <AttachmentsPanel recordType="expense" recordId={e.id} initial={e.attachments} removeBlockedReason={e.remove_blocked_reason}
        addBlockedReason={canAdd ? null : needsPermission("Record expenses", "Adding receipts")} />}
    </Drawer>
  );
}
