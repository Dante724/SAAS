import { useEffect, useRef, useState } from "react";
import { Paperclip, Plus } from "lucide-react";
import Drawer from "../../components/Drawer";
import AttachmentsPanel from "../../components/AttachmentsPanel";
import SkeletonRows from "../../components/SkeletonRows";
import ControlButton from "../../components/ControlButton";
import ViewSwitch from "../../components/ViewSwitch";
import Pager from "../../components/Pager";
import { TableEmpty } from "../../components/EmptyState";
import { BODY, HEAD, LoadFailed, RowsFailed, TABLE, TableSheet, Toolbar } from "../../components/Sheet";
import { useServerPage } from "../../hooks/useServerPage";
import { TEXT_BTN } from "../timesheets/parts";
import { api, idempotencyKey } from "../../api/client";
import { Field, Input } from "../../components/Field";
import DateField from "../../components/DateField";
import { useMe } from "../../context/Me";
import { money } from "../orders/types";
import { fmtDay } from "../../lib/serverTime";
import LockNote from "../../components/LockNote";
import { alertDialog, promptDialog } from "../../lib/dialog";
import { clickableRow } from "../../lib/clickable";
import TransactionDrawer from "../cash/TransactionDrawer";
import type { Attachment } from "../../lib/attachments";

type Expense = { id: string; description?: string; category?: string | null; amount?: number; expense_date?: string | null; recorded_by?: string | null; attachment_count: number; locked_reason?: string | null };
type ExpenseDetail = Expense & { attachments: Attachment[]; remove_blocked_reason?: string | null };
export type Missing = { kind: "expense" | "transaction"; id: string; description?: string | null; category?: string | null; amount: number; date?: string | null; account?: string | null; currency_symbol?: string | null };
type View = "all" | "missing";


/** P2-10: expense records with their receipts, and the money paid out that still has no receipt. */
export default function ExpensesPanel() {
  const { can } = useMe();
  const [view, setView] = useState<View>("all");
  const [open, setOpen] = useState<{ kind: "expense" | "transaction"; id: string } | null>(null);
  const [adding, setAdding] = useState(false), [editing, setEditing] = useState<Expense | null>(null);
  const mayAdd = can("can_create_expenses");
  // Paged on the server: a long list is never cut short, and its count is the real one.
  const all = useServerPage<Expense>("/finance/expenses"), missing = useServerPage<Missing>("/finance/missing-receipts");
  const load = () => { all.reload(); missing.reload(); };
  const pager = (l: typeof all | typeof missing, noun: string) => !!l.rows && l.total > 0 && <Pager sheet total={l.total} page={l.page} pageSize={l.pageSize} onPage={l.setPage} noun={noun} />;

  return (
    <div className="space-y-4">
      <Toolbar right={<ViewSwitch label="Which expenses" value={view} onChange={setView}
          views={[{ id: "all", label: "All expenses" }, { id: "missing", label: missing.total ? `Missing receipts ${missing.total}` : "Missing receipts" }]} />}>
        {/* W5: an expense can be recorded here, not only from Cash. Left out for a role without the right (like Orderry). */}
        {mayAdd && <ControlButton variant="main" aria-label="New expense" icon={<Plus size={16} aria-hidden />} onClick={() => setAdding(true)}>Expense</ControlButton>}
      </Toolbar>

      {view === "all" ? (
        <TableSheet footer={pager(all, "expenses")}>
          <table className={`${TABLE} fit-phone sm:min-w-[640px]`}>
            <thead><tr className={HEAD}><th>Date</th><th>What for</th><th className="max-sm:hidden">Category</th><th className="max-sm:hidden">Receipt</th><th className="text-right">Amount</th></tr></thead>
            <tbody className={BODY}>
              {all.err && <RowsFailed cols={5} what="expenses" onRetry={all.reload} />}
              {!all.rows && !all.err && <SkeletonRows cols={5} />}
              {all.rows?.length === 0 && !all.err && <TableEmpty cols={5} icon={<Paperclip size={18} aria-hidden />} title="No expenses yet" body="Rent, tools, fuel: record what the shop spends, and it comes off the profit." />}
              {all.rows?.map((e) => (
                <tr key={e.id} {...clickableRow(() => setOpen({ kind: "expense", id: e.id }))} className="cursor-pointer hover:bg-slate-50">
                  <td className="whitespace-nowrap">{fmtDay(e.expense_date) || "—"}</td>
                  <td className="font-medium text-ink-primary">{e.description || "—"}{e.category && <span className="block text-xs font-normal text-ink-tertiary sm:hidden">{e.category}</span>}</td>
                  <td className="max-sm:hidden">{e.category || "—"}</td>
                  <td className="max-sm:hidden">{e.attachment_count ? <span className="inline-flex items-center gap-1"><Paperclip size={14} aria-hidden />{e.attachment_count}</span> : <span className="text-amber-800">Missing</span>}</td>
                  <td className="whitespace-nowrap text-right font-medium tabular-nums text-ink-primary">{money(e.amount)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </TableSheet>
      ) : (
        <TableSheet footer={pager(missing, "missing receipts")}>
          <table className={`${TABLE} fit-phone sm:min-w-[640px]`}>
            <thead><tr className={HEAD}><th className="max-sm:hidden">Date</th><th>What for</th><th className="max-sm:hidden">Paid from</th><th className="text-right">Amount</th><th><span className="sr-only">Receipt</span></th></tr></thead>
            <tbody className={BODY}>
              {missing.err && <RowsFailed cols={5} what="missing receipts" onRetry={missing.reload} />}
              {!missing.rows && !missing.err && <SkeletonRows cols={5} />}
              {missing.rows?.length === 0 && !missing.err && <TableEmpty cols={5} icon={<Paperclip size={18} aria-hidden />} title="Every expense has its receipt" />}
              {missing.rows?.map((m) => (
                <tr key={`${m.kind}-${m.id}`}>
                  <td className="whitespace-nowrap max-sm:hidden">{fmtDay(m.date) || "—"}</td>
                  <td className="font-medium text-ink-primary">{m.description || "—"}<span className="block text-xs font-normal text-ink-tertiary sm:hidden">{fmtDay(m.date)}</span></td>
                  <td className="max-sm:hidden">{m.kind === "transaction" ? m.account || "Cashbox" : "Business expense"}</td>
                  <td className="whitespace-nowrap text-right font-medium tabular-nums text-ink-primary">{money(m.amount, m.currency_symbol || undefined)}</td>
                  <td className="text-right"><button type="button" onClick={() => setOpen({ kind: m.kind, id: m.id })} className={`${TEXT_BTN} whitespace-nowrap`}>{mayAdd || m.kind === "transaction" ? "Add receipt" : "Open"}</button></td>
                </tr>
              ))}
            </tbody>
          </table>
        </TableSheet>
      )}

      {adding && <NewExpenseDrawer categories={[...new Set((all.rows || []).map((r) => r.category).filter((c): c is string => !!c))]}
        onClose={() => setAdding(false)} onSaved={() => { setAdding(false); setView("all"); load(); }} />}
      {open?.kind === "expense" && <ExpenseDrawer id={open.id} canAdd={mayAdd} onEdit={(e) => { setOpen(null); setEditing(e); }} onClose={() => { setOpen(null); load(); }} />}
      {editing && <NewExpenseDrawer edit={editing} categories={[]} onClose={() => setEditing(null)} onSaved={() => { setEditing(null); load(); }} />}
      {open?.kind === "transaction" && <TransactionDrawer txnId={open.id} onClose={() => { setOpen(null); load(); }} />}
    </div>
  );
}

function ExpenseDrawer({ id, canAdd, onEdit, onClose }: { id: string; canAdd: boolean; onEdit: (e: Expense) => void; onClose: () => void }) {
  const [e, setE] = useState<ExpenseDetail | null>(null), [failed, setFailed] = useState(false);
  const load = () => { setFailed(false); api.get<ExpenseDetail>(`/finance/expenses/${id}`).then(setE).catch(() => setFailed(true)); };
  useEffect(load, [id]); // eslint-disable-line react-hooks/exhaustive-deps
  async function remove() {
    if (!e) return;
    const reason = await promptDialog(`Delete “${e.description || "this expense"}” (${money(e.amount)})? It stops counting in your profit. You can say why.`, { title: "Delete expense", defaultValue: "" });
    if (reason === null) return;
    try { await api.del(`/finance/expenses/${e.id}${reason.trim() ? `?reason=${encodeURIComponent(reason.trim())}` : ""}`); onClose(); }
    catch (x: any) { alertDialog(x?.message || "The expense wasn't deleted."); }
  }
  return (
    <Drawer label="Expense" title={e ? e.description || "Expense" : "Expense"} size="form"
      sub={e ? `${money(e.amount)} · ${fmtDay(e.expense_date) || "—"}${e.category ? ` · ${e.category}` : ""}` : undefined}
      onClose={onClose} footer={<>
        {canAdd && e && !e.locked_reason && <ControlButton variant="main" onClick={() => onEdit(e)}>Change</ControlButton>}
        <ControlButton onClick={onClose}>Close</ControlButton>
        {canAdd && e && !e.locked_reason && <ControlButton onClick={remove} className="ml-auto !text-rose-600">Delete</ControlButton>}
      </>}>
      {canAdd && e?.locked_reason && <LockNote>{e.locked_reason}</LockNote>}
      {failed && <LoadFailed what="this expense" onRetry={load} />}
      {!e && !failed && <div className="h-40 rounded-xl bg-slate-50 animate-pulse" />}
      {e && <AttachmentsPanel recordType="expense" recordId={e.id} initial={e.attachments} removeBlockedReason={e.remove_blocked_reason}
        addBlockedReason={null} canAdd={canAdd} />}
    </Drawer>
  );
}

/** W5: record a business expense from Finance › Expenses, with the endpoint Tekly Go's Receipt uses.
 *  Sent once per entry (Idempotency-Key), so a double-click or a retry records it once. A receipt can
 *  be added afterwards from the expense itself. */
/** A new expense, or the same form to put a recorded one right. */
function NewExpenseDrawer({ categories, edit, onClose, onSaved }: { categories: string[]; edit?: Expense; onClose: () => void; onSaved: () => void }) {
  const [what, setWhat] = useState(edit?.description || "");
  const [amount, setAmount] = useState(edit ? String(edit.amount ?? "") : "");
  const [category, setCategory] = useState(edit?.category || "");
  const [day, setDay] = useState(edit?.expense_date?.slice(0, 10) || "");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const key = useRef(idempotencyKey());
  const busyRef = useRef(false);
  const ready = !!what.trim() && Number(amount) > 0;
  async function save() {
    if (!ready || busyRef.current) return;
    busyRef.current = true; setBusy(true); setErr(null);
    try {
      const body = { description: what.trim(), amount: Number(amount), category: category.trim() || null, expense_date: day || null };
      if (edit) await api.patch(`/finance/expenses/${edit.id}`, body); else await api.postOnce("/finance/expenses", body, key.current);
      onSaved();
    } catch (e: any) { setErr(e?.message || "The expense wasn't saved. Try again."); }
    finally { busyRef.current = false; setBusy(false); }
  }
  return (
    <Drawer label={edit ? "Change expense" : "New expense"} title={edit ? "Change expense" : "New expense"} size="form" onClose={onClose}
      footer={<><ControlButton variant="main" onClick={save} disabled={!ready} busy={busy}>{edit ? "Save changes" : "Save expense"}</ControlButton><ControlButton onClick={onClose}>Cancel</ControlButton></>}>
      <div className="space-y-4">
        <Field label="What for" htmlFor="exp-what"><Input id="exp-what" value={what} onChange={(e) => setWhat(e.target.value)} maxLength={500} placeholder="e.g. Glue and screws" autoFocus /></Field>
        <Field label="Amount" htmlFor="exp-amount"><Input id="exp-amount" type="number" inputMode="decimal" min="0" step="0.01" value={amount} onChange={(e) => setAmount(e.target.value)} className="tabular-nums" placeholder="0.00" /></Field>
        <Field label="Category" htmlFor="exp-category" hint="Optional. Pick one you've used or type a new one.">
          <Input id="exp-category" list="exp-categories" value={category} onChange={(e) => setCategory(e.target.value)} maxLength={100} />
          <datalist id="exp-categories">{categories.map((c) => <option key={c} value={c} />)}</datalist>
        </Field>
        <Field label="Date" hint={edit ? undefined : "Leave blank for today."}><DateField mode="date" value={day} onChange={setDay} placeholder="Today" /></Field>
        {err && <p role="alert" className="text-xs text-rose-600">{err}</p>}
      </div>
    </Drawer>
  );
}
