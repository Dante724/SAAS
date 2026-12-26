import Tabs from "../../components/Tabs";
import { useEffect, useRef, useState } from "react";
import { Paperclip, Plus } from "lucide-react";
import Drawer from "../../components/Drawer";
import Button from "../../components/Button";
import AttachmentsPanel from "../../components/AttachmentsPanel";
import SkeletonRows from "../../components/SkeletonRows";
import { Badge } from "../../components/Card";
import { theadRowClass, TableCount } from "../../components/Table";
import { api, idempotencyKey } from "../../api/client";
import { Field, Input } from "../../components/Field";
import DateField from "../../components/DateField";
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
  const [adding, setAdding] = useState(false);
  const addWhy = can("can_create_expenses") ? null : needsPermission("Record expenses");

  const load = () => {
    api.get<{ items: Expense[] }>("/finance/expenses?limit=200").then((r) => setRows(r.items || [])).catch(() => setRows([]));
    api.get<{ items: Missing[] }>("/finance/missing-receipts?limit=200").then((r) => setMissing(r.items || [])).catch(() => setMissing([]));
  };
  useEffect(load, []);

  return (
    <div className="space-y-3">
      <div className="flex items-center gap-3 flex-wrap">
        {/* W5: an expense can be recorded here, not only from Cash. Greyed with the reason, never hidden. */}
        <Button variant="primary" icon={<Plus size={14} aria-hidden />} onClick={() => setAdding(true)} disabled={!!addWhy} title={addWhy || undefined}>New expense</Button>
        <Tabs label="Which expenses" look="chips" value={view} onChange={setView}
          tabs={[{ id: "all", label: "All expenses" }, { id: "missing", label: "Missing receipts", count: missing?.length || null }]} />
      </div>

      <div className="bg-white rounded-2xl border border-slate-200/90 shadow-clay-card overflow-hidden overflow-x-auto">
        {view === "all" ? (<>
          <table className="w-full text-left border-collapse text-xs">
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
          {rows && rows.length > 0 && <TableCount total={rows.length} noun="expenses" />}
        </>) : (<>
          <table className="w-full text-left border-collapse text-xs">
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
          {missing && missing.length > 0 && <TableCount total={missing.length} noun="missing receipts" />}
        </>)}
      </div>

      {adding && <NewExpenseDrawer categories={[...new Set((rows || []).map((r) => r.category).filter((c): c is string => !!c))]}
        onClose={() => setAdding(false)} onSaved={() => { setAdding(false); setView("all"); load(); }} />}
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

/** W5: record a business expense from Finance › Expenses, with the endpoint Tekly Go's Receipt uses.
 *  Sent once per entry (Idempotency-Key), so a double-click or a retry records it once. A receipt can
 *  be added afterwards from the expense itself. */
function NewExpenseDrawer({ categories, onClose, onSaved }: { categories: string[]; onClose: () => void; onSaved: () => void }) {
  const [what, setWhat] = useState("");
  const [amount, setAmount] = useState("");
  const [category, setCategory] = useState("");
  const [day, setDay] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const key = useRef(idempotencyKey());
  const busyRef = useRef(false);
  const ready = !!what.trim() && Number(amount) > 0;
  async function save() {
    if (!ready || busyRef.current) return;
    busyRef.current = true; setBusy(true); setErr(null);
    try {
      await api.postOnce("/finance/expenses", { description: what.trim(), amount: Number(amount), category: category.trim() || null, expense_date: day || null }, key.current);
      onSaved();
    } catch (e: any) { setErr(e?.message || "The expense wasn't saved. Try again."); }
    finally { busyRef.current = false; setBusy(false); }
  }
  return (
    <Drawer label="New expense" title="New expense" size="sm" onClose={onClose}
      footer={<><Button variant="primary" onClick={save} disabled={!ready} busy={busy}>Save expense</Button><Button variant="secondary" onClick={onClose}>Cancel</Button></>}>
      <div className="space-y-4">
        <Field label="What for" htmlFor="exp-what"><Input id="exp-what" value={what} onChange={(e) => setWhat(e.target.value)} maxLength={500} placeholder="e.g. Glue and screws" autoFocus /></Field>
        <Field label="Amount" htmlFor="exp-amount"><Input id="exp-amount" type="number" inputMode="decimal" min="0" step="0.01" value={amount} onChange={(e) => setAmount(e.target.value)} className="tabular-nums" placeholder="0.00" /></Field>
        <Field label="Category" htmlFor="exp-category" hint="Optional. Pick one you've used or type a new one.">
          <Input id="exp-category" list="exp-categories" value={category} onChange={(e) => setCategory(e.target.value)} maxLength={100} />
          <datalist id="exp-categories">{categories.map((c) => <option key={c} value={c} />)}</datalist>
        </Field>
        <Field label="Date" hint="Leave blank for today."><DateField mode="date" value={day} onChange={setDay} placeholder="Today" /></Field>
        {err && <p role="alert" className="text-xs text-rose-600">{err}</p>}
      </div>
    </Drawer>
  );
}
