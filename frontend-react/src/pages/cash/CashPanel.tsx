import SkeletonRows from "../../components/SkeletonRows";
import TeklySelect from "../../components/TeklySelect";
import { useEffect, useRef, useState } from "react";
import { M } from "../../components/Shell";
import Dialog from "../../components/Dialog";
import { api, idempotencyKey } from "../../api/client";
import { useMe } from "../../context/Me";
import NewAccountDrawer, { Account, ACCOUNT_ACTIONS } from "./NewAccountDrawer";

// The cashbox's Access tab (old cashboxes have no list and allow everything).
const allows = (a: Account | null | undefined, act: string) => !!a && (a.allowed_actions ?? ACCOUNT_ACTIONS).includes(act as any);
const NOT_ALLOWED = "This cashbox doesn't allow it. Change it on the cashbox's Access tab.";
const hiddenBalance = <span className="text-ink-tertiary font-medium">Hidden</span>;
import CashDrawer from "./CashDrawer";
import Pager from "../../components/Pager";
import { accountSymbol, money } from "../orders/types";
import { promptDialog } from "../../lib/dialog";
import { todayTotals, txnDirection } from "../../lib/cashStats";
import { isoDate } from "../../lib/localDate";
import { useServerPage } from "../../hooks/useServerPage";
import { fmtServerTime } from "../../lib/serverTime";
import { fmtShop, shopToday, useShopClock } from "../../lib/shopTime";
import { btnGhost, btnPrimary } from "../invoices/billing";
import { loadFailed } from "../../lib/notice";
import { clickable } from "../../lib/clickable";
import { Badge } from "../../components/Card";
import { theadRowClass } from "../../components/Table";
import TransactionDrawer from "./TransactionDrawer";

const ROW_TIME: Intl.DateTimeFormatOptions = { month: "short", day: "numeric", year: "numeric", hour: "numeric", minute: "2-digit" };
type TxnSummary = { count: number; income: number; expense: number; today_in?: number; today_out?: number; today_net?: number };
type Txn = { id: string; txn_type?: string; amount?: number; account?: string; account_id?: string; cash_flow_item?: string; comment?: string; actual_date?: string; status?: string; balance_after?: number; reverses_txn_id?: string; void_reason?: string; ref_type?: string; ref_id?: string;
  // From the server: a client/supplier cash leg out of step with its contact that nobody has accepted
  // yet (accept-split), and a supplier payment that can still be reversed.
  split_pending?: boolean; supplier_payment_reversible?: boolean;
  // P2-07/P2-09: tags, why it can't be edited (sent to QuickBooks/Xero, deleted) and how many files
  tags?: { id: string; name: string }[]; locked_reason?: string | null; attachment_count?: number };
type FlowItem = { id: string; name?: string; direction?: string };

const PAY_LABEL: Record<string, string> = { cash: "Cash", card: "Card", bank: "Bank", online: "Online", upi: "UPI" };
const payLabel = (p?: string) => (p ? PAY_LABEL[p] || (p.charAt(0).toUpperCase() + p.slice(1).replace(/_/g, " ")) : "");
const KIND_LABEL: Record<string, string> = { income: "Income", expense: "Expense", transfer: "Transfer" };
const iconFor = (a: Account) => a.icon || (a.payment_option === "cash" ? "payments" : a.payment_option === "card" ? "credit_card" : "account_balance");

export default function CashPanel() {
  const { can, me } = useMe();
  // Creating a cashbox needs this permission (P6); without it the add buttons are left out (like Orderry).
  const mayNewBox = can("can_manage_accounts");
  // H-44 (owner rule, 22 Dec): a button the role can't use is hidden, not shown-then-refused. Each
  // matches the right the server enforces (correct/edit, delete/restore, transfer).
  const mayCorrect = can("can_correct_transactions");
  const mayDeleteTxn = can("can_delete_transactions");
  const mayTransfer = can("can_transfer_money");
  // The cash side of a work order / invoice / sale / payroll run can never be deleted here (the
  // server refuses it — delete the document instead), so that button is hidden on those rows too.
  const DOCUMENT_LEGS = ["order", "invoice", "sale", "payroll_run", "refund", "client_return", "purchase_return"];
  // The server counts "today" on the shop's clock, so the day asked for and each row's date are
  // on the shop's clock too (the browser's put a late-evening row on the wrong day).
  const { tz } = useShopClock();
  const [accounts, setAccounts] = useState<Account[]>([]);
  const [sel, setSel] = useState<Account | null>(null);
  const [flow, setFlow] = useState<FlowItem[]>([]);
  const [menu, setMenu] = useState<string | null>(null);
  const [drawer, setDrawer] = useState<null | { edit: Account | null }>(null);
  const [modal, setModal] = useState<null | "income" | "expense" | "transfer">(null);
  const [form, setForm] = useState<any>({});
  const [toast, setToast] = useState<string | null>(null);
  const [editTxn, setEditTxn] = useState<string | null>(null);   // P2-08: the transaction edit screen
  const flash = (m: string) => { setToast(m); setTimeout(() => setToast(null), 2400); };

  function loadAccounts(keepSel = true) {
    return api.get<{ items: Account[] }>("/cash/accounts").then((r) => {
      const items = r.items || []; setAccounts(items);
      setSel((cur) => keepSel && cur ? items.find((a) => a.id === cur.id) || items[0] || null : items[0] || null);
      return items;
    }).catch(() => setAccounts([]));
  }
  useEffect(() => { loadAccounts(false); api.get<{ items: FlowItem[] }>("/cash/flow-items").then((r) => setFlow(r.items || [])).catch(loadFailed("cash flow items")); }, []);
  // The ledger pages on the server; its totals come from the same request (SQL over every row),
  // so they stay full-set however many pages there are.
  // Unticked "View account transactions" hides the rows from staff who can't set up cashboxes.
  const txnsHidden = !!sel && !allows(sel, "transactions") && !can("can_manage_accounts");
  const tp = useServerPage<Txn, { summary?: TxnSummary }>("/cash/transactions",
    { account_id: sel?.id, summary: "true", day: tz ? shopToday(tz) : isoDate() }, { pageSize: 50, enabled: !!sel && !txnsHidden });
  const txns = sel ? tp.rows : null;

  // One key per entry: a retry of the same entry (failed or timed-out click) reuses it, so the
  // server posts it once; opening a new entry or a successful post starts a fresh one.
  const entryKey = useRef(idempotencyKey());
  function openTxn(kind: "income" | "expense") { entryKey.current = idempotencyKey(); setForm({ amount: "", cash_flow_item_id: "", comment: "" }); setMenu(null); setModal(kind); }
  function openTransfer() { entryKey.current = idempotencyKey(); setForm({ to_account_id: accounts.find((a) => a.id !== sel?.id && allows(a, "transfer_in"))?.id || "", amount: "", comment: "" }); setMenu(null); setModal("transfer"); }

  // One entry at a time: a double-click must not send it twice or say "recorded" twice (S4).
  const [saving, setSaving] = useState(false);
  const savingRef = useRef(false);
  async function submit() {
    if (savingRef.current) return;
    savingRef.current = true; setSaving(true);
    try {
      if (modal === "transfer") {
        await api.postOnce("/cash/transfer", { from_account_id: sel!.id, to_account_id: form.to_account_id, amount: parseFloat(form.amount), comment: form.comment || null }, entryKey.current);
      } else {
        await api.postOnce("/cash/transactions", { account_id: sel!.id, txn_type: modal, amount: parseFloat(form.amount), cash_flow_item_id: form.cash_flow_item_id || null, comment: form.comment || null }, entryKey.current);
      }
      entryKey.current = idempotencyKey();
      flash(`${KIND_LABEL[modal || ""] || "Entry"} recorded`); setModal(null);
      const items = await loadAccounts(); const cur = (items as Account[]).find((a) => a.id === sel!.id); if (cur) setSel(cur); tp.reload();
    } catch (e: any) { flash(`Failed: ${e.message}`); } finally { savingRef.current = false; setSaving(false); }
  }

  const sym = accountSymbol(sel?.currency_code);   // F12: any currency, not a 5-entry map
  // Pagination — 50/page on the server, back to page 1 when the selected account changes.
  const txnTotal = tp.total;
  const pageTxns = txns || [];
  const sm = tp.extra?.summary;
  const live = { length: sm?.count ?? 0 };
  const income = sm?.income ?? 0;
  const expense = sm?.expense ?? 0;

  async function reloadTxns() {
    const items = await loadAccounts(); const cur = (items as Account[]).find((a) => a.id === sel!.id); if (cur) setSel({ ...cur });
    tp.reload();
  }
  async function correctTxn(t: Txn) {
    const raw = await promptDialog("Correction amount (signed: +increase, −reduce):", { defaultValue: "" }); if (raw === null) return;
    const delta = parseFloat(raw); if (!delta) { flash("Enter a non-zero amount"); return; }
    const reason = await promptDialog("Reason (required):", { defaultValue: "" }); if (!reason || !reason.trim()) { flash("A reason is required"); return; }
    try { await api.post(`/cash/transactions/${t.id}/correct`, { delta, reason: reason.trim() }); flash("Correction posted"); await reloadTxns(); }
    catch (e: any) { flash(`Failed: ${e.message}`); }
  }
  async function deleteTxn(t: Txn) {
    // null = Cancel / Escape / backdrop → abort; "" = OK with no reason → still void.
    const reason = await promptDialog("Delete this transaction? Optional reason:", { defaultValue: "" }); if (reason === null) return;
    try { await api.del(`/cash/transactions/${t.id}${reason ? `?reason=${encodeURIComponent(reason)}` : ""}`); flash("Transaction voided"); await reloadTxns(); }
    catch (e: any) { flash(`Failed: ${e.message}`); }
  }
  async function acceptSplit(t: Txn) {
    const reason = await promptDialog("Accept this transaction as settled on the contact's side? Say how it was settled (required):", { defaultValue: "" });
    if (reason === null) return;
    if (!reason.trim()) { flash("A reason is required"); return; }
    try { await api.post(`/cash/transactions/${t.id}/accept-split`, { reason: reason.trim() }); flash("Accepted as settled"); await reloadTxns(); }
    catch (e: any) { flash(`Failed: ${e.message}`); }
  }
  async function reverseSupplierPayment(t: Txn) {
    const reason = await promptDialog(`Reverse this supplier payment? ${money(Math.abs(t.amount || 0), sym)} goes back into ${sel?.name || "the cashbox"} and you owe the supplier it again. Reason (required):`, { defaultValue: "" });
    if (reason === null) return;
    if (!reason.trim()) { flash("A reason is required"); return; }
    try { await api.postOnce(`/suppliers/${t.ref_id}/payments/${t.id}/reverse`, { reason: reason.trim() }, idempotencyKey()); flash("Supplier payment reversed"); await reloadTxns(); }
    catch (e: any) { flash(`Failed: ${e.message}`); }
  }
  async function restoreTxn(t: Txn) {
    try { await api.post(`/cash/transactions/${t.id}/restore`, {}); flash("Transaction restored"); await reloadTxns(); }
    catch (e: any) { flash(`Failed: ${e.message}`); }
  }

  const tt = sm ? { in: sm.today_in ?? 0, out: sm.today_out ?? 0, net: sm.today_net ?? 0 } : todayTotals([]);

  return (
    <>
      <div className="flex-1 flex flex-col md:flex-row overflow-y-auto md:overflow-hidden">
        {/* LEFT: cashbox rail (stacks above the detail on narrow screens) */}
        <aside className="md:w-56 flex-shrink-0 border-b md:border-b-0 md:border-r border-slate-200/80 bg-white/40 md:overflow-y-auto px-6 py-3.5 md:py-5 md:pr-3 space-y-2">
          <div className="text-xs font-semibold text-ink-tertiary px-1 pb-0.5">Cashboxes</div>
          {accounts.map((a) => {
            const active = sel?.id === a.id;
            return (
              <div key={a.id} {...clickable(() => setSel(a))} className={`relative flex items-center gap-2.5 bg-white rounded-2xl border p-2.5 cursor-pointer transition-all shadow-clay-sm ${active ? "border-primary ring-2 ring-primary/15" : "border-slate-200/90 hover:border-primary/40"}`}>
                <M n={iconFor(a)} c="text-base text-ink-tertiary shrink-0" />
                <div className="min-w-0 flex-1">
                  <div className="text-xs font-semibold text-ink-primary truncate">{a.name}</div>
                  <div className="font-mono text-xs font-semibold text-ink-secondary">{a.balance == null ? hiddenBalance : money(a.balance, accountSymbol(a.currency_code))}</div>
                </div>
                <button aria-label="More options" aria-haspopup="menu" aria-expanded={menu === a.id} onClick={(e) => { e.stopPropagation(); setMenu(menu === a.id ? null : a.id); }} className="text-ink-tertiary hover:text-ink-primary p-1 -m-0.5 rounded-md shrink-0"><M n="more_vert" c="text-base" /></button>
                {menu === a.id && (
                  <div className="absolute z-20 right-2 top-10 bg-white border border-slate-200 rounded-xl shadow-clay-drawer p-1.5 w-40 text-xs" onClick={(e) => e.stopPropagation()}>
                    {can("can_create_incomes") && <button onClick={() => { setSel(a); openTxn("income"); }} disabled={!allows(a, "income")} title={allows(a, "income") ? undefined : NOT_ALLOWED} className="disabled:opacity-40 disabled:cursor-not-allowed flex items-center gap-2 w-full text-left px-2.5 py-2 rounded-lg hover:bg-emerald-50 text-emerald-700 font-semibold"><M n="add" c="text-sm" />Income</button>}
                    {can("can_create_expenses") && <button onClick={() => { setSel(a); openTxn("expense"); }} disabled={!allows(a, "expense")} title={allows(a, "expense") ? undefined : NOT_ALLOWED} className="disabled:opacity-40 disabled:cursor-not-allowed flex items-center gap-2 w-full text-left px-2.5 py-2 rounded-lg hover:bg-rose-50 text-rose-700 font-semibold"><M n="remove" c="text-sm" />Expense</button>}
                    {mayTransfer && <button onClick={() => { setSel(a); openTransfer(); }} disabled={!allows(a, "transfer_out")} title={allows(a, "transfer_out") ? undefined : NOT_ALLOWED} className="disabled:opacity-40 disabled:cursor-not-allowed flex items-center gap-2 w-full text-left px-2.5 py-2 rounded-lg hover:bg-slate-50 text-ink-secondary font-semibold"><M n="swap_horiz" c="text-sm" />Transfer</button>}
                    <div className="border-t border-slate-100 my-1" />
                    <button onClick={() => { setMenu(null); setDrawer({ edit: a }); }} className="flex items-center gap-2 w-full text-left px-2.5 py-2 rounded-lg hover:bg-slate-50 text-ink-secondary font-semibold"><M n="settings" c="text-sm" />Configure / rename</button>
                  </div>
                )}
              </div>
            );
          })}
          {mayNewBox && <button onClick={() => setDrawer({ edit: null })} className="w-full rounded-2xl border-2 border-dashed border-slate-300 text-ink-tertiary hover:border-primary/60 hover:text-primary hover:bg-blue-50/20 py-3 flex items-center justify-center gap-1.5 text-xs font-semibold transition-all"><M n="add" c="text-base" />Cashbox</button>}
        </aside>

        {/* RIGHT: hero + drawer controls + activity */}
        <div className="flex-1 min-w-0 md:overflow-y-auto p-6 space-y-4">
          {!accounts.length ? (
            <div className="bg-white rounded-2xl border border-slate-200/90 shadow-clay-card p-12 flex flex-col items-center text-center">
              <M n="point_of_sale" c="text-3xl text-ink-tertiary mb-3" />
              <h3 className="text-base font-semibold text-ink-primary">{mayNewBox ? "Add your first cashbox" : "No cashboxes yet"}</h3>
              <p className="text-xs text-ink-tertiary max-w-sm mt-1">{mayNewBox ? "A cashbox is where money lands — your till, a card account, UPI, petty cash. Create one to start taking payments and tracking the drawer." : "A cashbox is where money lands — your till, a card account, UPI, petty cash. None have been set up for you yet."}</p>
              {mayNewBox && <button aria-label="New cashbox" onClick={() => setDrawer({ edit: null })} className={`${btnPrimary} mt-4`}><M n="add" c="text-sm" />Cashbox</button>}
            </div>
          ) : (
          <>
          {/* The selected cashbox: today's glance */}
          <div className="bg-white rounded-2xl border border-slate-200/90 shadow-clay-card p-6">
            <div className="flex items-center gap-2.5 mb-3">
              <div className="text-sm font-semibold text-ink-primary">{sel?.name || "—"}</div>
              {sel?.payment_option && <Badge size="sm">{payLabel(sel.payment_option)}</Badge>}
            </div>
            {/* The balance shows once, in the list beside this (design audit 22 Dec 2026); here: today only. */}
            <div className="grid grid-cols-3 gap-px mt-1 rounded-2xl overflow-hidden border border-slate-200/80 bg-slate-200/60">
              <div className="bg-white p-3.5"><div className="text-xs font-semibold text-ink-tertiary ">In today</div><div className={`tabular-nums text-lg font-semibold mt-0.5 ${tt.in ? "text-emerald-600" : "text-ink-primary"}`}>{money(tt.in, sym)}</div></div>
              <div className="bg-white p-3.5"><div className="text-xs font-semibold text-ink-tertiary ">Out today</div><div className={`tabular-nums text-lg font-semibold mt-0.5 ${tt.out ? "text-rose-600" : "text-ink-primary"}`}>{money(tt.out, sym)}</div></div>
              <div className="bg-white p-3.5"><div className="text-xs font-semibold text-ink-tertiary ">Net today</div><div className={`tabular-nums text-lg font-semibold mt-0.5 ${tt.net >= 0 ? "text-ink-primary" : "text-rose-600"}`}>{money(tt.net, sym)}</div></div>
            </div>
          </div>

          {/* Drawer (shift) controls — only cash boxes have a physical till to open/close/count */}
          {sel?.payment_option === "cash"
            ? <CashDrawer sym={sym} currencyCode={sel?.currency_code || me?.currency_code} />
            : <div className="bg-slate-50/70 rounded-2xl border border-dashed border-slate-200 p-3.5 flex items-center gap-2.5 text-xs text-ink-tertiary"><M n="info" c="text-base" />No physical drawer on a {sel?.payment_option === "card" ? "card" : "cashless"} account — record income, expenses, and transfers below.</div>}

          {/* ACTIVITY: command bar + ledger */}
          <div className="bg-white rounded-2xl border border-slate-200/90 shadow-clay-card overflow-hidden">
            <div className="px-4 py-3 border-b border-slate-100 space-y-2.5">
              <div className="flex items-baseline gap-1.5 flex-wrap">
                <span className="text-sm font-semibold text-ink-primary">Activity</span>
                <span className="text-xs text-ink-tertiary">· {sel?.name || "—"} · {live.length} transaction{live.length === 1 ? "" : "s"}</span>
              </div>
              <div className="flex items-center gap-2 flex-wrap">
                {can("can_create_incomes") && <button onClick={() => sel && openTxn("income")} disabled={!allows(sel, "income")} title={sel && !allows(sel, "income") ? NOT_ALLOWED : undefined} className={btnGhost}><M n="add" c="text-sm text-emerald-600" />Income</button>}
                {can("can_create_expenses") && <button onClick={() => sel && openTxn("expense")} disabled={!allows(sel, "expense")} title={sel && !allows(sel, "expense") ? NOT_ALLOWED : undefined} className={btnGhost}><M n="remove" c="text-sm text-rose-600" />Expense</button>}
                {mayTransfer && <button onClick={() => sel && openTransfer()} disabled={!allows(sel, "transfer_out") || accounts.length < 2} title={sel && !allows(sel, "transfer_out") ? NOT_ALLOWED : undefined} className={btnGhost}><M n="swap_horiz" c="text-sm" />Transfer</button>}
              </div>
            </div>
            <div className="overflow-x-auto">
            <table className="w-full text-left border-collapse text-xs">
              <thead><tr className={theadRowClass}>
                <th className="py-3 px-4">Created</th><th className="py-3 px-4">Comment</th><th className="py-3 px-4">Category</th><th className="py-3 px-4 text-right">Income</th><th className="py-3 px-4 text-right">Expense</th><th className="py-3 px-4 text-right">Balance</th><th className="py-3 px-4 text-right">Actions</th>
              </tr></thead>
              <tbody className="divide-y divide-slate-100 font-medium text-ink-secondary">
                {txnsHidden && <tr><td colSpan={7} className="py-12 px-4 text-center text-xs text-ink-tertiary">This cashbox's transactions are hidden. Whoever sets up cashboxes can change it on its Access tab.</td></tr>}
                {!txnsHidden && !txns && <SkeletonRows cols={7} />}
                {!txnsHidden && txns?.length === 0 && (
                  <tr><td colSpan={7} className="py-16 px-4 text-center"><div className="flex flex-col items-center gap-2"><M n="account_balance_wallet" c="text-3xl text-ink-placeholder" /><div className="text-sm font-semibold text-ink-secondary">Nothing here yet</div><div className="text-xs text-ink-tertiary">Add income or expenses to track your transactions.</div></div></td></tr>
                )}
                {!txnsHidden && pageTxns.map((t) => {
                  const inc = txnDirection(t) === "in";
                  const del = t.status === "deleted";
                  const corrected = t.status === "corrected";
                  // a voided row is struck through, but its actions (Restore, Accept) stay readable
                  const dim = del ? "opacity-50 line-through" : "";
                  return (
                    <tr key={t.id} className="hover:bg-blue-50/30" title={del ? `Deleted${t.void_reason ? `: ${t.void_reason}` : ""}` : corrected ? "Corrected — see the linked adjustment row" : ""}>
                      <td className={`py-2.5 px-4 text-ink-tertiary whitespace-nowrap ${dim}`}>{(tz ? fmtShop(t.actual_date, tz, ROW_TIME) : fmtServerTime(t.actual_date, ROW_TIME)) || "—"}</td>
                      <td className={`py-2.5 px-4 text-ink-primary font-semibold ${dim}`}>{t.comment || "—"}{corrected && <Badge tone="warning" size="sm" className="ml-2 no-underline">Corrected</Badge>}{t.reverses_txn_id && <Badge tone="info" size="sm" className="ml-2 no-underline">Adjustment</Badge>}{t.split_pending && <span title="Only the till moved; the contact's balance didn't. Settle it with the contact, then accept it here."><Badge tone="warning" size="sm" className="ml-2 no-underline">Out of step with contact</Badge></span>}{(t.tags || []).map((g) => <Badge key={g.id} size="sm" className="ml-2 no-underline">{g.name}</Badge>)}{!!t.attachment_count && <span className="ml-2 inline-flex items-center gap-0.5 text-ink-tertiary no-underline" title={`${t.attachment_count} file${t.attachment_count === 1 ? "" : "s"} attached`}><M n="attach_file" c="text-sm" />{t.attachment_count}</span>}</td>
                      <td className={`py-2.5 px-4 ${dim}`}>{t.cash_flow_item || "—"}</td>
                      <td className={`py-2.5 px-4 text-right tabular-nums font-semibold text-emerald-600 ${dim}`}>{inc ? money(Math.abs(t.amount || 0), sym) : ""}</td>
                      <td className={`py-2.5 px-4 text-right tabular-nums font-semibold text-rose-600 ${dim}`}>{!inc ? money(Math.abs(t.amount || 0), sym) : ""}</td>
                      <td className={`py-2.5 px-4 text-right tabular-nums text-ink-tertiary ${dim}`}>{t.balance_after != null ? money(t.balance_after, sym) : "—"}</td>
                      <td className="py-2.5 px-4 text-right whitespace-nowrap no-underline">
                        {t.split_pending && can("can_correct_transactions") && <button onClick={() => acceptSplit(t)} className="text-xs font-semibold text-primary hover:underline mr-3">Accept</button>}
                        {del ? (
                          mayDeleteTxn && <button onClick={() => restoreTxn(t)} className="text-xs font-semibold text-sky-600 hover:underline">Restore</button>
                        ) : (
                          <>
                            {mayCorrect && <button onClick={() => setEditTxn(t.id)} className="text-xs font-semibold text-primary hover:underline mr-3">Edit</button>}
                            {t.supplier_payment_reversible && t.ref_id && can("can_manage_inventory") && mayDeleteTxn && <button onClick={() => reverseSupplierPayment(t)} className="text-xs font-semibold text-primary hover:underline mr-3">Reverse payment</button>}
                            {mayCorrect && <button onClick={() => correctTxn(t)} className="text-xs font-semibold text-amber-600 hover:underline mr-3">Correct</button>}
                            {mayDeleteTxn && !DOCUMENT_LEGS.includes(t.ref_type || "") && <button onClick={() => deleteTxn(t)} className="text-xs font-semibold text-rose-600 hover:underline">Delete</button>}
                          </>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
              {txns && txns.length > 0 && (
                <tfoot><tr className="bg-slate-50/70 border-t border-slate-200 text-xs font-semibold text-ink-primary"><td className="py-2.5 px-4" colSpan={3}>Total ({live.length})</td><td className={`py-2.5 px-4 text-right tabular-nums ${income ? "text-emerald-600" : ""}`}>{money(income, sym)}</td><td className={`py-2.5 px-4 text-right tabular-nums ${expense ? "text-rose-600" : ""}`}>{money(expense, sym)}</td><td className="py-2.5 px-4 text-right tabular-nums">{money(sel?.balance, sym)}</td><td className="py-2.5 px-4"></td></tr></tfoot>
              )}
            </table>
            </div>
            {txns && txnTotal > 0 && <Pager total={txnTotal} page={tp.page} pageSize={tp.pageSize} onPage={tp.setPage} noun="transactions" />}
          </div>
          </>
          )}
        </div>
      </div>

      {/* income/expense/transfer modal */}
      {modal && sel && (
        <Dialog size="sm" title={`${modal === "transfer" ? "Transfer money" : `Record ${modal}`} · ${sel.name}`} onClose={() => setModal(null)}
          footer={<><button onClick={submit} disabled={saving} className={btnPrimary}>{KIND_LABEL[modal]}</button><button onClick={() => setModal(null)} className={btnGhost}>Cancel</button></>}>
            {modal === "transfer" && (
              <div><label className="block text-xs font-semibold text-ink-tertiary mb-1">To cashbox</label><TeklySelect value={form.to_account_id} onChange={(e) => setForm({ ...form, to_account_id: e.target.value })} className="glass-input w-full py-2 px-3 text-xs font-semibold rounded-xl">{accounts.filter((a) => a.id !== sel.id).map((a) => <option key={a.id} value={a.id} disabled={!allows(a, "transfer_in")}>{a.name}{allows(a, "transfer_in") ? "" : " (doesn't take transfers)"}</option>)}</TeklySelect></div>
            )}
            <div><label className="block text-xs font-semibold text-ink-tertiary mb-1">Amount ({sym})</label><input type="number" value={form.amount} onChange={(e) => setForm({ ...form, amount: e.target.value })} className="glass-input w-full py-2 px-3 text-sm font-semibold tabular-nums rounded-xl" /></div>
            {modal !== "transfer" && (
              <div><label className="block text-xs font-semibold text-ink-tertiary mb-1">Category</label><TeklySelect value={form.cash_flow_item_id} onChange={(e) => setForm({ ...form, cash_flow_item_id: e.target.value })} className="glass-input w-full py-2 px-3 text-xs font-semibold rounded-xl"><option value="">— None —</option>{flow.filter((f) => !f.direction || f.direction === modal).map((f) => <option key={f.id} value={f.id}>{f.name}</option>)}</TeklySelect></div>
            )}
            <div><label className="block text-xs font-semibold text-ink-tertiary mb-1">Comment</label><input value={form.comment} onChange={(e) => setForm({ ...form, comment: e.target.value })} className="glass-input w-full py-2 px-3 text-xs rounded-xl" placeholder="Optional…" /></div>
        </Dialog>
      )}

      {editTxn && <TransactionDrawer txnId={editTxn} sym={sym} onClose={() => setEditTxn(null)} onSaved={() => { tp.reload(); flash("Transaction updated"); }} />}
      {drawer && <NewAccountDrawer edit={drawer.edit} onClose={() => setDrawer(null)} onSaved={() => { setDrawer(null); loadAccounts(); flash(drawer.edit ? "Cashbox updated" : "Cashbox added"); }} />}
      {toast && <div className="fixed bottom-6 left-1/2 -translate-x-1/2 bg-ink-primary text-white text-xs font-semibold px-4 py-2.5 rounded-xl shadow-clay-drawer z-[70]">{toast}</div>}
    </>
  );
}
