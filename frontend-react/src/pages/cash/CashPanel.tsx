import SkeletonRows from "../../components/SkeletonRows";
import TeklySelect from "../../components/TeklySelect";
import { useEffect, useRef, useState } from "react";
import { M } from "../../components/Shell";
import Dialog from "../../components/Dialog";
import { api, idempotencyKey } from "../../api/client";
import { useMe } from "../../context/Me";
import NewAccountDrawer, { Account, ACCOUNT_ACTIONS, ICONS } from "./NewAccountDrawer";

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
import { loadFailed } from "../../lib/notice";
import { Badge } from "../../components/Card";
import ControlButton from "../../components/ControlButton";
import FloatingMenu from "../../components/FloatingMenu";
import { BODY, HEAD, LoadFailed, RowsFailed, TABLE, TableSheet } from "../../components/Sheet";
import { INPUT, LABEL } from "../orders/jobSheet";
import { Stat, STRIP } from "../timesheets/parts";
import TransactionDrawer from "./TransactionDrawer";

const ROW_TIME: Intl.DateTimeFormatOptions = { month: "short", day: "numeric", year: "numeric", hour: "numeric", minute: "2-digit" };
type TxnSummary = { count: number; income: number; expense: number; today_in?: number; today_out?: number; today_net?: number };
type Txn = { id: string; txn_type?: string; amount?: number; account?: string; account_id?: string; cash_flow_item?: string; comment?: string; actual_date?: string; status?: string; balance_after?: number; reverses_txn_id?: string; void_reason?: string; ref_type?: string; ref_id?: string;
  // From the server: a client/supplier cash leg out of step with its contact that nobody has accepted
  // yet (accept-split), and a supplier payment that can still be reversed.
  split_pending?: boolean; supplier_payment_reversible?: boolean;
  // What this person may do with this row, worked out by the server with the same rules it enforces.
  can_correct?: boolean; can_delete?: boolean; can_restore?: boolean;
  /** The amount with its corrections counted in. */ net_amount?: number;
  // P2-07/P2-09: tags, why it can't be edited (sent to QuickBooks/Xero, deleted) and how many files
  tags?: { id: string; name: string }[]; locked_reason?: string | null; attachment_count?: number };
type FlowItem = { id: string; name?: string; direction?: string };

const PAY_LABEL: Record<string, string> = { cash: "Cash", card: "Card", bank: "Bank", online: "Online", upi: "UPI" };
const payLabel = (p?: string) => (p ? PAY_LABEL[p] || (p.charAt(0).toUpperCase() + p.slice(1).replace(/_/g, " ")) : "");
const KIND_LABEL: Record<string, string> = { income: "Income", expense: "Expense", transfer: "Transfer" };
// An icon name the app doesn't have falls back to the one for its payment option, never a blank circle.
const iconFor = (a: Account) => a.icon && ICONS.includes(a.icon) ? a.icon : (a.payment_option === "cash" ? "payments" : a.payment_option === "card" ? "credit_card" : "account_balance");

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
  const [failed, setFailed] = useState(false), [loaded, setLoaded] = useState(false);
  const [correcting, setCorrecting] = useState<Txn | null>(null);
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
      const items = r.items || []; setAccounts(items); setFailed(false); setLoaded(true);
      setSel((cur) => keepSel && cur ? items.find((a) => a.id === cur.id) || items[0] || null : items[0] || null);
      return items;
    }).catch(() => { setFailed(true); return null; });   // what was on screen stays; it is never "no cashboxes"
  }
  useEffect(() => { loadAccounts(false); api.get<{ items: FlowItem[] }>("/cash/flow-items").then((r) => setFlow(r.items || [])).catch(loadFailed("cash flow items")); }, []);
  // The ledger pages on the server; its totals come from the same request (SQL over every row),
  // so they stay full-set however many pages there are.
  // Unticked "View account transactions" hides the rows from staff who can't set up cashboxes.
  const txnsHidden = !!sel && !allows(sel, "transactions") && !can("can_manage_accounts");
  const tp = useServerPage<Txn, { summary?: TxnSummary }>("/cash/transactions",
    { account_id: sel?.id, summary: "true", day: tz ? shopToday(tz) : isoDate() }, { pageSize: 50, enabled: !!sel && !txnsHidden });
  // Rows of the cashbox that was open before are never shown under this one's name.
  const txns = sel && !tp.err && (!tp.rows?.[0]?.account_id || tp.rows[0].account_id === sel.id) ? tp.rows : null;

  // One key per entry: a retry of the same entry (failed or timed-out click) reuses it, so the
  // server posts it once; opening a new entry or a successful post starts a fresh one.
  const entryKey = useRef(idempotencyKey());
  function openTxn(kind: "income" | "expense") { entryKey.current = idempotencyKey(); setForm({ amount: "", cash_flow_item_id: "", comment: "" }); setMenu(null); setModal(kind); }
  function openTransfer(from: Account | null = sel) { entryKey.current = idempotencyKey(); setForm({ to_account_id: accounts.find((a) => a.id !== from?.id && allows(a, "transfer_in"))?.id || "", amount: "", comment: "" }); setMenu(null); setModal("transfer"); }

  // One entry at a time: a double-click must not send it twice or say "recorded" twice (S4).
  const [saving, setSaving] = useState(false);
  const savingRef = useRef(false);
  const [formErr, setFormErr] = useState<string | null>(null);
  useEffect(() => setFormErr(null), [modal]);
  async function submit() {
    if (savingRef.current || !modal || !sel) return;
    const amount = Number(form.amount);
    if (!(amount > 0)) { setFormErr("Enter an amount above zero."); return; }
    if (modal === "transfer" && !form.to_account_id) { setFormErr("Pick the cashbox the money goes to."); return; }
    savingRef.current = true; setSaving(true); setFormErr(null);
    try {
      if (modal === "transfer") {
        await api.postOnce("/cash/transfer", { from_account_id: sel.id, to_account_id: form.to_account_id, amount, comment: form.comment || null }, entryKey.current);
      } else {
        await api.postOnce("/cash/transactions", { account_id: sel.id, txn_type: modal, amount, cash_flow_item_id: form.cash_flow_item_id || null, comment: form.comment || null }, entryKey.current);
      }
      entryKey.current = idempotencyKey();
      flash(`${KIND_LABEL[modal]} recorded`); setModal(null);
      // Recorded. If the new balance doesn't load, the list says so; the entry didn't fail.
      void reloadTxns();
    } catch (e: any) { setFormErr(e?.message || "It wasn't recorded. Try again."); } finally { savingRef.current = false; setSaving(false); }
  }

  const sym = accountSymbol(sel?.currency_code);   // F12: any currency, not a 5-entry map
  // Pagination — 50/page on the server, back to page 1 when the selected account changes.
  const txnTotal = tp.total;
  const pageTxns = txns || [];
  const sm = tp.extra?.summary;
  const live = { length: sm?.count ?? 0 };
  const income = sm?.income ?? 0;
  const expense = sm?.expense ?? 0;

  const reloadTxns = async () => { tp.reload(); await loadAccounts(); };
  async function deleteTxn(t: Txn) {
    // null = Cancel / Escape / backdrop → abort; "" = OK with no reason → still void.
    const reason = await promptDialog("Delete this transaction? You can say why.", { defaultValue: "" }); if (reason === null) return;
    try { await api.del(`/cash/transactions/${t.id}${reason ? `?reason=${encodeURIComponent(reason)}` : ""}`); flash("Transaction voided"); await reloadTxns(); }
    catch (e: any) { flash(e?.message || "That didn't work. Try again."); }
  }
  async function acceptSplit(t: Txn) {
    const reason = await promptDialog("Accept this transaction as settled on the contact's side? Say how it was settled (required):", { defaultValue: "" });
    if (reason === null) return;
    if (!reason.trim()) { flash("A reason is required"); return; }
    try { await api.post(`/cash/transactions/${t.id}/accept-split`, { reason: reason.trim() }); flash("Accepted as settled"); await reloadTxns(); }
    catch (e: any) { flash(e?.message || "That didn't work. Try again."); }
  }
  async function reverseSupplierPayment(t: Txn) {
    const reason = await promptDialog(`Reverse this supplier payment? ${money(Math.abs(t.amount || 0), sym)} goes back into ${sel?.name || "the cashbox"} and you owe the supplier it again. Reason (required):`, { defaultValue: "" });
    if (reason === null) return;
    if (!reason.trim()) { flash("A reason is required"); return; }
    try { await api.postOnce(`/suppliers/${t.ref_id}/payments/${t.id}/reverse`, { reason: reason.trim() }, idempotencyKey()); flash("Supplier payment reversed"); await reloadTxns(); }
    catch (e: any) { flash(e?.message || "That didn't work. Try again."); }
  }
  async function restoreTxn(t: Txn) {
    try { await api.post(`/cash/transactions/${t.id}/restore`, {}); flash("Transaction restored"); await reloadTxns(); }
    catch (e: any) { flash(e?.message || "That didn't work. Try again."); }
  }

  const tt = sm ? { in: sm.today_in ?? 0, out: sm.today_out ?? 0, net: sm.today_net ?? 0 } : todayTotals([]);

  const entryButtons = (a: Account | null, run: (fn: () => void) => void, cls?: string) => {
    const why = (act: string) => a && !allows(a, act) ? NOT_ALLOWED : undefined;
    const btn = (label: string, act: string, icon: string, tone: string, go: () => void, off = false) => cls
      ? <button key={label} type="button" role="menuitem" onClick={() => run(go)} disabled={!allows(a, act) || off} title={why(act)} className={cls}><M n={icon} c={`text-base ${tone}`} />{label}</button>
      : <ControlButton key={label} onClick={() => run(go)} disabled={!allows(a, act) || off} title={why(act)} icon={<M n={icon} c={`text-base ${tone}`} />}>{label}</ControlButton>;
    return <>
      {can("can_create_incomes") && btn("Income", "income", "add", "text-emerald-700", () => openTxn("income"))}
      {can("can_create_expenses") && btn("Expense", "expense", "remove", "text-rose-600", () => openTxn("expense"))}
      {mayTransfer && btn("Transfer", "transfer_out", "swap_horiz", "text-ink-tertiary", () => openTransfer(a), accounts.length < 2)}
    </>;
  };
  const MENU_ROW = "flex w-full items-center gap-2.5 rounded-md px-2.5 py-2 text-left text-sm text-ink-primary hover:bg-slate-50 disabled:cursor-not-allowed disabled:text-ink-disabled max-sm:min-h-[44px]";
  const ACT = "hit44 text-label font-medium hover:underline";
  const headers = ["Created", "Comment", "Category", "Income", "Expense", "Balance", "Actions"];

  return (
    <>
      <div className="flex flex-1 flex-col overflow-y-auto xl:flex-row xl:overflow-hidden">
        {/* LEFT: the cashboxes, one sheet (above the detail on narrow screens) */}
        <aside aria-label="Cashboxes" className="flex-shrink-0 space-y-2.5 px-6 pt-5 max-sm:px-4 xl:w-64 xl:overflow-y-auto xl:pb-5 xl:pr-1">
          {accounts.length > 0 && <div className="overflow-hidden rounded-lg bg-white shadow-control">
            <ul className="divide-y divide-[rgb(var(--c-hairline))] sm:max-xl:grid sm:max-xl:grid-cols-3 sm:max-xl:divide-y-0">
              {accounts.map((a) => {
                const active = sel?.id === a.id;
                return (
                  <li key={a.id} className={`relative flex items-center ${active ? "bg-primary/[0.06] shadow-[inset_2px_0_0_rgb(var(--c-primary))]" : "hover:bg-slate-50"}`}>
                    <button type="button" aria-pressed={active} onClick={() => setSel(a)} className="flex min-h-[56px] min-w-0 flex-1 items-center gap-3 py-2 pl-4 text-left focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-primary/40">
                      <M n={iconFor(a)} c={`text-base shrink-0 ${active ? "text-primary" : "text-ink-tertiary"}`} />
                      <span className="min-w-0 flex-1">
                        <span className="block truncate text-sm font-medium text-ink-primary">{a.name}</span>
                        <span className="block text-sm tabular-nums text-ink-secondary">{a.balance == null ? hiddenBalance : money(a.balance, accountSymbol(a.currency_code))}</span>
                      </span>
                    </button>
                    <button type="button" id={`box-menu-${a.id}`} aria-label={`More options for ${a.name || "this cashbox"}`} aria-haspopup="menu" aria-expanded={menu === a.id} onClick={() => setMenu(menu === a.id ? null : a.id)} className="hit44 mr-2 grid h-8 w-8 shrink-0 place-items-center rounded-md text-ink-tertiary hover:bg-slate-100 hover:text-ink-primary"><M n="more_vert" c="text-base" /></button>
                    {menu === a.id && (
                      <FloatingMenu anchorSel={`[id="box-menu-${a.id}"]`} label={`More options for ${a.name || "this cashbox"}`} align="end" width={208} onClose={() => setMenu(null)}>
                        <div className="p-1.5">
                          {entryButtons(a, (go) => { setMenu(null); setSel(a); go(); }, MENU_ROW)}
                          {mayNewBox && <button type="button" role="menuitem" onClick={() => { setMenu(null); setDrawer({ edit: a }); }} className={MENU_ROW}><M n="settings" c="text-base text-ink-tertiary" />Configure</button>}
                        </div>
                      </FloatingMenu>
                    )}
                  </li>
                );
              })}
            </ul>
          </div>}
          {mayNewBox && accounts.length > 0 && <ControlButton onClick={() => setDrawer({ edit: null })} icon={<M n="add" c="text-base" />} className="w-full max-sm:h-11 sm:max-xl:w-auto">Cashbox</ControlButton>}
        </aside>

        {/* RIGHT: today, the drawer, the ledger */}
        <div className="min-w-0 flex-1 space-y-4 px-6 py-5 max-sm:px-4 xl:overflow-y-auto">
          {failed && <LoadFailed what="the cashboxes" onRetry={() => loadAccounts()} />}
          {!accounts.length ? (failed ? null : !loaded ? <p role="status" className="text-sm text-ink-tertiary">Loading…</p> : (
            <div className="flex flex-col items-start rounded-lg bg-white p-6 shadow-control">
              <h3 className="text-base font-semibold text-ink-primary">{mayNewBox ? "Add your first cashbox" : "No cashboxes yet"}</h3>
              <p className="mt-1 max-w-md text-sm text-ink-secondary">A cashbox is where money lands: your till, a card account, petty cash. {mayNewBox ? "Add one to start taking payments and tracking the drawer." : "None have been set up for you yet."}</p>
              {mayNewBox && <ControlButton variant="main" aria-label="New cashbox" onClick={() => setDrawer({ edit: null })} icon={<M n="add" c="text-base" />} className="mt-4">Cashbox</ControlButton>}
            </div>
          )) : (
          <>
          <div className="flex flex-wrap items-center gap-2.5">
            <h2 className="text-[22px] font-semibold leading-7 text-ink-primary">{sel?.name || "—"}</h2>
            {sel?.payment_option && <Badge size="sm">{payLabel(sel.payment_option)}</Badge>}
          </div>
          {/* The balance shows once, in the list beside this (design audit 22 Dec 2026); here: today only. */}
          {!txnsHidden && <div className={`${STRIP} grid-cols-3`}>
            <Stat label="In today" value={sm ? money(tt.in, sym) : "—"} good={!!sm && tt.in > 0} />
            <Stat label="Out today" value={sm ? money(tt.out, sym) : "—"} bad={!!sm && tt.out > 0} />
            <Stat label="Net today" value={sm ? money(tt.net, sym) : "—"} bad={!!sm && tt.net < 0} />
          </div>}

          {/* Drawer (shift) controls: only a cash box has a till to open, count and close */}
          {sel?.payment_option === "cash" && <CashDrawer sym={sym} currencyCode={sel?.currency_code || me?.currency_code} locationId={sel?.location_id} onMoved={() => void reloadTxns()} />}

          <section aria-label="Activity" className="space-y-2.5">
            <div className="flex flex-wrap items-center gap-2.5">
              {entryButtons(sel, (go) => go())}
              {sm && <span className="ml-auto text-label text-ink-tertiary max-sm:ml-0 max-sm:w-full">{live.length} transaction{live.length === 1 ? "" : "s"}</span>}
            </div>
            <TableSheet footer={txns && txnTotal > 0 && <Pager sheet total={txnTotal} page={tp.page} pageSize={tp.pageSize} onPage={tp.setPage} noun="transactions" />}>
            <table className={`${TABLE} phone-rows sm:min-w-[680px] xl:min-w-[860px]`}>
              <thead><tr className={HEAD}>{headers.map((h, i) => <th key={h} className={i > 2 ? "text-right" : undefined}>{h}</th>)}</tr></thead>
              <tbody className={BODY}>
                {txnsHidden && <tr><td colSpan={7} className="text-ink-tertiary">This cashbox's transactions are hidden. Whoever sets up cashboxes can change it on its Access tab.</td></tr>}
                {!txnsHidden && tp.err && <RowsFailed cols={7} what="the transactions" onRetry={tp.reload} />}
                {!txnsHidden && !tp.err && !txns && <SkeletonRows cols={7} />}
                {!txnsHidden && txns?.length === 0 && <tr><td colSpan={7} className="text-ink-tertiary">Nothing here yet. Payments, income and expenses for this cashbox show up in this list.</td></tr>}
                {!txnsHidden && pageTxns.map((t) => {
                  const inc = txnDirection(t) === "in";
                  const del = t.status === "deleted";
                  const corrected = t.status === "corrected";
                  // a voided row is struck through, but its actions (Restore, Accept) stay readable
                  const dim = del ? "opacity-50 line-through" : "";
                  const canDelete = mayDeleteTxn && (t.can_delete ?? !DOCUMENT_LEGS.includes(t.ref_type || ""));
                  return (
                    <tr key={t.id} className="hover:bg-slate-50" title={del ? `Deleted${t.void_reason ? `: ${t.void_reason}` : ""}` : corrected ? "Corrected: see the linked adjustment row" : ""}>
                      <td className={`p-sub whitespace-nowrap ${dim}`}>{(tz ? fmtShop(t.actual_date, tz, ROW_TIME) : fmtServerTime(t.actual_date, ROW_TIME)) || "—"}</td>
                      <td className={`p-main text-ink-primary ${dim}`}>{t.comment || "—"}{corrected && <Badge tone="warning" size="sm" className="ml-2 no-underline">Corrected</Badge>}{t.reverses_txn_id && <Badge tone="info" size="sm" className="ml-2 no-underline">Adjustment</Badge>}{t.split_pending && <span title="Only the till moved; the contact's balance didn't. Settle it with the contact, then accept it here."><Badge tone="warning" size="sm" className="ml-2 no-underline">Out of step with contact</Badge></span>}{(t.tags || []).map((g) => <Badge key={g.id} size="sm" className="ml-2 no-underline">{g.name}</Badge>)}{!!t.attachment_count && <span className="ml-2 inline-flex items-center gap-0.5 text-ink-tertiary no-underline" title={`${t.attachment_count} file${t.attachment_count === 1 ? "" : "s"} attached`}><M n="attach_file" c="text-sm" />{t.attachment_count}</span>}</td>
                      <td className={`p-none ${dim}`}>{t.cash_flow_item || (t.txn_type === "transfer" ? "Transfer" : "—")}</td>
                      <td className={`p-amt whitespace-nowrap text-right font-medium tabular-nums text-emerald-700 ${dim}`}>{inc ? money(Math.abs(t.amount || 0), sym) : ""}</td>
                      <td className={`p-amt whitespace-nowrap text-right font-medium tabular-nums text-rose-600 ${dim}`}>{!inc ? money(Math.abs(t.amount || 0), sym) : ""}</td>
                      <td data-label="Balance" className={`p-side whitespace-nowrap text-right tabular-nums ${dim}`}>{t.balance_after != null ? money(t.balance_after, sym) : "—"}</td>
                      <td className="p-act whitespace-nowrap text-right no-underline"><span className="inline-flex gap-3.5">
                        {t.split_pending && mayCorrect && <button onClick={() => acceptSplit(t)} className={`${ACT} text-primary`}>Accept</button>}
                        {del ? (
                          mayDeleteTxn && (t.can_restore ?? true) && <button onClick={() => restoreTxn(t)} className={`${ACT} text-primary`}>Restore</button>
                        ) : (
                          <>
                            {mayCorrect && <button onClick={() => setEditTxn(t.id)} className={`${ACT} text-primary`}>Edit</button>}
                            {t.supplier_payment_reversible && t.ref_id && can("can_manage_inventory") && mayDeleteTxn && <button onClick={() => reverseSupplierPayment(t)} className={`${ACT} text-primary`}>Reverse payment</button>}
                            {mayCorrect && (t.can_correct ?? true) && <button onClick={() => setCorrecting(t)} className={`${ACT} text-ink-secondary`}>Correct</button>}
                            {canDelete && <button onClick={() => deleteTxn(t)} className={`${ACT} text-rose-600`}>Delete</button>}
                          </>
                        )}
                      </span></td>
                    </tr>
                  );
                })}
              </tbody>
              {txns && txns.length > 0 && (
                <tfoot><tr className="text-ink-primary"><td colSpan={3} className="p-main">Total ({live.length})</td><td className={`p-amt text-right tabular-nums ${income ? "text-emerald-700" : ""}`}>{money(income, sym)}</td><td data-label="Out" className={`p-side text-right tabular-nums ${expense ? "text-rose-600" : ""}`}>{money(expense, sym)}</td><td data-label="Balance" className="p-sub text-right tabular-nums max-sm:!text-left">{sel?.balance == null ? hiddenBalance : money(sel.balance, sym)}</td><td></td></tr></tfoot>
              )}
            </table>
            </TableSheet>
          </section>
          </>
          )}
        </div>
      </div>

      {/* income/expense/transfer */}
      {modal && sel && (
        <Dialog size="form" title={modal === "transfer" ? "Transfer money" : `Record ${modal}`} sub={modal === "transfer" ? `From ${sel.name}` : modal === "income" ? `Into ${sel.name}` : `Out of ${sel.name}`} onClose={() => setModal(null)}
          footer={<><ControlButton variant="main" onClick={submit} disabled={saving}>{KIND_LABEL[modal]}</ControlButton><ControlButton onClick={() => setModal(null)}>Cancel</ControlButton></>}>
          <form className="space-y-4" onSubmit={(e) => { e.preventDefault(); void submit(); }}>
            {modal === "transfer" && (
              <label className="block"><span className={LABEL}>To cashbox</span><TeklySelect value={form.to_account_id} onChange={(e) => setForm({ ...form, to_account_id: e.target.value })} className={INPUT}><option value="" disabled>Pick a cashbox</option>{accounts.filter((a) => a.id !== sel.id).map((a) => <option key={a.id} value={a.id} disabled={!allows(a, "transfer_in")}>{a.name}{allows(a, "transfer_in") ? "" : " (doesn't take transfers)"}</option>)}</TeklySelect></label>
            )}
            <label className="block"><span className={LABEL}>Amount ({sym})</span><input autoFocus type="number" inputMode="decimal" min="0" step="0.01" value={form.amount} onChange={(e) => setForm({ ...form, amount: e.target.value })} className={`${INPUT} tabular-nums`} placeholder="0.00" /></label>
            {modal !== "transfer" && (
              <label className="block"><span className={LABEL}>Category</span><TeklySelect value={form.cash_flow_item_id} onChange={(e) => setForm({ ...form, cash_flow_item_id: e.target.value })} className={INPUT}><option value="">No category</option>{flow.filter((f) => !f.direction || f.direction === modal).map((f) => <option key={f.id} value={f.id}>{f.name}</option>)}</TeklySelect></label>
            )}
            <label className="block"><span className={LABEL}>Comment</span><input value={form.comment} onChange={(e) => setForm({ ...form, comment: e.target.value })} className={INPUT} placeholder="Optional" /></label>
            {formErr && <p role="alert" className="text-label text-rose-600">{formErr}</p>}
            <button type="submit" hidden />
          </form>
        </Dialog>
      )}
      {correcting && <CorrectDialog t={correcting} sym={sym} onClose={() => setCorrecting(null)} onSaved={() => { setCorrecting(null); flash("Correction recorded"); void reloadTxns(); }} />}

      {editTxn && <TransactionDrawer txnId={editTxn} sym={sym} onClose={() => setEditTxn(null)} onSaved={() => { tp.reload(); flash("Transaction updated"); }} />}
      {drawer && <NewAccountDrawer edit={drawer.edit} onClose={() => setDrawer(null)} onSaved={() => { setDrawer(null); loadAccounts(); flash(drawer.edit ? "Cashbox updated" : "Cashbox added"); }} />}
      {toast && <div className="fixed bottom-6 left-1/2 -translate-x-1/2 z-[70] rounded-lg bg-ink-primary px-4 py-2.5 text-sm font-medium text-white shadow-lg">{toast}</div>}
    </>
  );
}

/** Put a wrong amount right: type what it should have been. The difference is added as its own row. */
function CorrectDialog({ t, sym, onClose, onSaved }: { t: Txn; sym?: string; onClose: () => void; onSaved: () => void }) {
  const out = (t.amount || 0) < 0, now = Math.abs(t.net_amount ?? t.amount ?? 0);
  const [right, setRight] = useState(""), [reason, setReason] = useState("");
  const [err, setErr] = useState<string | null>(null), [busy, setBusy] = useState(false);
  const sending = useRef(false);
  const n = right.trim() === "" ? NaN : Number(right);
  // The ledger keeps money out as a minus, so a smaller expense is a plus.
  const delta = n >= 0 ? Math.round((n - now) * (out ? -1 : 1) * 100) / 100 : 0;
  async function save() {
    if (sending.current) return;
    if (!(n >= 0)) { setErr("Enter the amount it should have been."); return; }
    if (!delta) { setErr("That's the amount it already has."); return; }
    if (!reason.trim()) { setErr("Say why it's being corrected."); return; }
    sending.current = true; setBusy(true); setErr(null);
    try { await api.post(`/cash/transactions/${t.id}/correct`, { delta, reason: reason.trim() }); onSaved(); }
    catch (e: any) { setErr(e?.message || "It wasn't corrected. Try again."); }
    finally { sending.current = false; setBusy(false); }
  }
  return (
    <Dialog size="form" title="Correct the amount" sub={`${t.comment || (out ? "Expense" : "Income")}, recorded as ${money(now, sym)}. It stays in the list, and the difference is added as its own row.`} onClose={onClose}
      footer={<><ControlButton variant="main" onClick={save} busy={busy}>Correct</ControlButton><ControlButton onClick={onClose}>Cancel</ControlButton></>}>
      <form className="space-y-4" onSubmit={(e) => { e.preventDefault(); void save(); }}>
        <label className="block"><span className={LABEL}>Right amount ({sym})</span><input autoFocus type="number" inputMode="decimal" min="0" step="0.01" value={right} onChange={(e) => setRight(e.target.value)} placeholder={String(now)} className={`${INPUT} tabular-nums`} /></label>
        <label className="block"><span className={LABEL}>Reason</span><input value={reason} maxLength={300} onChange={(e) => setReason(e.target.value)} className={INPUT} /></label>
        {err && <p role="alert" className="text-label text-rose-600">{err}</p>}
        <button type="submit" hidden />
      </form>
    </Dialog>
  );
}
