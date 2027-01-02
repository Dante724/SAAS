import { useEffect, useRef, useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import Shell, { M } from "../../components/Shell";
import Tabs from "../../components/Tabs";
import DateField from "../../components/DateField";
import ControlButton from "../../components/ControlButton";
import { TableEmpty } from "../../components/EmptyState";
import SkeletonRows from "../../components/SkeletonRows";
import { BODY, HEAD, LoadFailed, RowsFailed, SearchBox, TABLE, TableSheet, Toolbar } from "../../components/Sheet";
import { api, idempotencyKey, openAuthedDoc } from "../../api/client";
import Pager from "../../components/Pager";
import { money } from "../orders/types";
import { fmtServerTime } from "../../lib/serverTime";
import { balanceView } from "../../lib/balance";
import { alertDialog, confirmDialog, promptDialog, selectDialog } from "../../lib/dialog";
import { isoDate, isoMonth } from "../../lib/localDate";
import { shopToday, useShopClock } from "../../lib/shopTime";
import { useMe, hasFeature, PAYROLL_PERMS } from "../../context/Me";
import CashPanel from "../cash/CashPanel";
import VoidableList from "../../components/VoidableList";
import PayrollCalcPanel from "./PayrollCalcPanel";
import ExpensesPanel from "./ExpensesPanel";
import PayoutDialog, { Payouts } from "./PayoutDialog";
import InvoiceDrawer from "../invoices/InvoiceDrawer";
import ClientDrawer from "../orders/ClientDrawer";
import SupplierPanel from "../clients/SupplierPanel";
import Drawer from "../../components/Drawer";
import { clickableRow } from "../../lib/clickable";
import ProfitLoss from "./ProfitLoss";
import { dayRange, notCounted, type Unconverted } from "./pnl";
import { loadFailed } from "../../lib/notice";
import { Badge } from "../../components/Card";
import { Panel, Stat, STRIP, TEXT_BTN } from "../timesheets/parts";
export { dayRange, revenueMarks, type PnlFootnote } from "./pnl";

const RUNS = 50;      // payroll runs on a page

type Tab = "cashboxes" | "overview" | "pnl" | "expenses" | "reconcile" | "balances" | "refunds" | "payroll";
type Account = { id: string; name?: string; balance?: number; payment_option?: string; is_virtual?: boolean; currency_code?: string | null; currency_symbol?: string | null };
type Balance = { id: string; name?: string; phone?: string; balance?: number };

// A raw API value ("high", "draft") as a sentence-case label ("High", "Draft").
const sentence = (s?: string | null) => { const t = String(s || "").replace(/[_-]+/g, " ").trim().toLowerCase(); return t ? t[0].toUpperCase() + t.slice(1) : ""; };
/** The Finance tabs this role can use. A role with payroll rights but no finance right (a
 *  bookkeeper who only runs payroll) gets just Payroll; the rest are left out, as in Settings.
 *  Payroll needs its own rights even with the finance right: it shows everyone's pay (QA H1). */
export function financeTabs(can: (code?: string) => boolean, payrollOn: boolean): Tab[] {
  const payroll: Tab[] = payrollOn && PAYROLL_PERMS.every((c) => can(c)) ? ["payroll"] : [];
  if (!can("can_view_finance")) return payroll;
  // Profit & loss needs the profit right (GET /finance/pnl is can_see_profit); a finance role without
  // it would only get 403 and an empty tab, so leave the tab out for them.
  return [...(can("can_view_cashbox") ? ["cashboxes" as Tab] : []), "overview",
          ...(can("can_see_profit") ? ["pnl" as Tab] : []), "expenses", "reconcile", "balances", "refunds", ...payroll];
}
const TAB_LABEL: Record<Tab, string> = { cashboxes: "Cashboxes", overview: "Overview", pnl: "Profit & loss", expenses: "Expenses",
  reconcile: "Reconcile", balances: "Customer balances", refunds: "Refunds", payroll: "Payroll" };

export default function FinanceHub({ initialTab }: { initialTab?: Tab } = {}) {
  const { can, me } = useMe();
  const navigate = useNavigate();
  const tabIds = financeTabs(can, hasFeature(me, "payroll"));
  const financeOk = can("can_view_finance");
  // A link can name the tab and, for Profit & loss, the dates (/finance?tab=pnl&from=&to=): Home's
  // profit opens here on the same period, so the two show the same number.
  const [sp] = useSearchParams();
  const [asked] = useState(() => {
    const t = sp.get("tab") || "", a = sp.get("from") || "", b = sp.get("to") || "", day = /^\d{4}-\d{2}-\d{2}$/;
    return { tab: (Object.keys(TAB_LABEL) as Tab[]).find((k) => k === t), ...(day.test(a) && day.test(b) && a <= b ? { from: a, to: b } : {}) };
  });
  const [pickedTab, setTab] = useState<Tab>(asked.tab || initialTab || (financeOk ? "overview" : "payroll"));
  // A tab this role can't use (an old link, or payroll off on the plan) falls back to the first it can.
  const tab: Tab = tabIds.includes(pickedTab) ? pickedTab : tabIds[0] ?? pickedTab;
  const [exFrom, setExFrom] = useState("");   // accountant export range (blank = current month)
  const [exTo, setExTo] = useState("");
  const INV_PAGE_SIZE = 50;
  const [payingOut, setPayingOut] = useState(false), [payoutTick, setPayoutTick] = useState(0);
  // The record behind a line, opened here so it can be put right without losing the list.
  const [rec, setRec] = useState<{ type: string; id: string } | null>(null);
  const closeRec = () => { setRec(null); if (tab === "reconcile") loadRecon(); if (tab === "balances") loadBalances(); };
  async function looked(id: string) {
    try { await api.post(`/finance/shifts/${id}/review`, {}); loadRecon(); }
    catch (e: any) { alertDialog(e?.message || "That wasn't saved. Try again."); }
  }
  // What didn't load, by name. A list that failed says so; it never reads as empty, settled or ₹0.
  const [failed, setFailed] = useState<Record<string, boolean>>({});
  function read<T>(what: string, path: string, done: (r: T) => void) {
    return api.get<T>(path).then((r) => { done(r); setFailed((f) => ({ ...f, [what]: false })); })
      .catch(() => setFailed((f) => ({ ...f, [what]: true })));
  }
  const [fin, setFin] = useState<any>(null);
  const [cash, setCash] = useState<any>(null);
  const [balances, setBalances] = useState<Balance[] | null>(null);
  const [runs, setRuns] = useState<any[] | null>(null);
  const [runPage, setRunPage] = useState(1), [runTotal, setRunTotal] = useState(0);
  const [runBusy, setRunBusy] = useState(false);
  const [month, setMonth] = useState<string>(() => isoMonth());
  // "The month is over" goes by the shop's clock (the browser's until the shop's timezone loads).
  const { tz: shopTz, failed: shopClockFailed } = useShopClock();
  // Payroll opens on the shop's month, which can differ from this computer's near midnight.
  const monthPicked = useRef(false);
  useEffect(() => { if (shopTz && !monthPicked.current) setMonth(shopToday(shopTz).slice(0, 7)); }, [shopTz]);
  const shopMonth = shopTz ? shopToday(shopTz).slice(0, 7) : isoMonth();
  const [pack, setPack] = useState<any>(null);
  const [pnl, setPnl] = useState<any>(null);
  const [pnlBusy, setPnlBusy] = useState(false);
  const [recon, setRecon] = useState<{ items: any[]; count: number } | null>(null);
  // Finance list pagination — 50/page, reset to 1 when the tab changes.
  const [finPage, setFinPage] = useState(1);
  useEffect(() => { setFinPage(1); }, [tab]);
  const [balQ, setBalQ] = useState("");
  useEffect(() => { setFinPage(1); }, [balQ]);
  const balWords = balQ.trim().toLowerCase(), balDigits = balWords.replace(/\D/g, "");
  const balRows = (balances || []).filter((b) => !balWords || (b.name || "").toLowerCase().includes(balWords)
    || (balDigits.length > 2 && (b.phone || "").replace(/\D/g, "").includes(balDigits)));
  const owed = (balances || []).reduce((n, b) => n + Math.max(0, b.balance || 0), 0), credit = (balances || []).reduce((n, b) => n + Math.max(0, -(b.balance || 0)), 0);
  const balPages = Math.max(1, Math.ceil(balRows.length / INV_PAGE_SIZE));
  const pageBal = balRows.slice((Math.min(finPage, balPages) - 1) * INV_PAGE_SIZE, Math.min(finPage, balPages) * INV_PAGE_SIZE);
  // QA 2026-12-18 M2: Profit & loss opens on this month so far on the shop's clock (the browser's
  // only if the shop's timezone can't be loaded), as soon as that clock is known. When Overview's
  // period from the server arrives and differs, it moves to that, unless dates were picked.
  const [pFromPick, setPFrom] = useState(asked.tab === "pnl" ? asked.from || "" : "");
  const [pToPick, setPTo] = useState(asked.tab === "pnl" ? asked.to || "" : "");
  const shopNow = shopTz ? shopToday(shopTz) : isoDate();
  const pFrom = pFromPick || fin?.profit_period?.date_from || `${shopNow.slice(0, 7)}-01`;
  const pTo = pToPick || fin?.profit_period?.date_to || shopNow;
  const pnlDefaultsReady = !!fin?.profit_period || !!shopTz || shopClockFailed;
  const pnlLoaded = useRef<string | null>(null);   // the range last asked for; a newer ask wins
  async function loadPnl() {
    const range = `date_from=${pFrom}&date_to=${pTo}`;
    pnlLoaded.current = range;
    setPnlBusy(true);
    let pnlFailed = false;
    try { const r = await api.get<any>(`/finance/pnl?${range}`); if (pnlLoaded.current === range) setPnl(r); }
    catch { if (pnlLoaded.current === range) { setPnl(null); pnlFailed = true; } } finally { if (pnlLoaded.current === range) { setPnlBusy(false); setFailed((f) => ({ ...f, pnl: pnlFailed })); } }
  }
  const loadRuns = (page = runPage): unknown => read<{ items: any[]; total?: number }>("runs", `/payroll/runs?skip=${(page - 1) * RUNS}&limit=${RUNS}`, (r) => { if (!r.items?.length && page > 1) { setRunPage(page - 1); loadRuns(page - 1); return; } setRuns(r.items || []); setRunTotal(r.total ?? (r.items || []).length); });
  // Refs block a second click that lands before React re-renders the disabled button.
  const runBusyRef = useRef(false);
  async function runPayroll() {
    if (runBusyRef.current) return;
    runBusyRef.current = true; setRunBusy(true);
    try {
      const [y, m] = month.split("-").map(Number);
      const end = new Date(y, m, 0).getDate();
      // Drafts the whole team for the month; the single-run endpoint needs an employee.
      const r = await api.post<{ accrued?: number; skipped?: number; results?: { status: string; employee_name?: string; reason?: string }[] }>("/payroll/run-all", { period_start: `${month}-01`, period_end: `${month}-${String(end).padStart(2, "0")}`, draft: true });
      loadRuns();
      // Anyone left out is named with the reason, so nobody is missed without knowing.
      const left = (r?.results || []).filter((x) => x.status === "skipped" || x.status === "error");
      if (left.length) await alertDialog(left.map((x) => [x.employee_name, x.reason].filter(Boolean).join(": ") || "Left out").join("\n"),
        `${left.length} ${left.length === 1 ? "person was" : "people were"} left out`);
    } catch (e: any) { await alertDialog(`Could not run payroll: ${e.message}`); } finally { runBusyRef.current = false; setRunBusy(false); }
  }
  const [payingId, setPayingId] = useState<string | null>(null); const payingRef = useRef(false);
  const payKeys = useRef<Record<string, string>>({});   // Idempotency-Key per payroll run being paid
  async function markPaid(run: { id: string; gross_total?: number }) {
    const id = run.id;
    if (payingRef.current) return;
    payingRef.current = true;
    try {
      // The pay leaves a real cashbox: it's posted there as a Payroll expense (and shows in the P&L).
      // Someone who runs payroll without the finance right gets the accounts from Payroll, by name
      // only: the balance is finance data, so the "has ₹…" sentence and the warning are left out.
      const pool: Account[] = financeOk ? accounts
        : ((await api.get<{ items: Account[] }>("/payroll/pay-accounts").catch(() => ({ items: [] as Account[] }))).items || []);
      // QA 17 Dec 2026 (H3): pay is in the shop's currency, so only accounts held in it are offered
      // (a USD till took "$9,500" for a ₹9,500 run). The server refuses any other.
      const base = (me?.currency_code || "").toUpperCase();   // "" = not set: the server decides
      const home = (c?: string | null) => !base || !c || c.toUpperCase() === base;
      const tills = pool.filter((a) => !a.is_virtual && home(a.currency_code));
      if (!tills.length) { await alertDialog(`Add a cashbox or bank account${me?.currency_code ? ` in ${me.currency_code}` : ""} first. The pay is taken out of it.`); return; }
      const labels = tills.map((a, i) => `${a.name || "Cashbox"}${tills.findIndex((b) => b.name === a.name) !== i ? ` (${i + 1})` : ""}`);
      const picked = tills.length === 1 ? labels[0] : await selectDialog("Which account is the pay coming out of?", labels, { title: "Mark paid", confirmLabel: "Next" });
      if (!picked) return;
      const acct = tills[labels.indexOf(picked)];
      // Say what's in the account, and warn (not block) when the pay is more than that (finance only:
      // a payroll-only role gets no balances). Every account offered is in the shop's currency.
      const bal = acct.balance ?? 0, gross = run.gross_total ?? 0;
      const hasBal = acct.balance != null;
      const sym = acct.currency_symbol || undefined;   // the shop's own symbol, as /cash/summary gives it
      const has = hasBal ? ` ${picked} has ${money(bal, sym)}.` : "";
      const short = hasBal && gross > bal ? ` That's more than ${picked} has, so it will be left below zero, at ${money(bal - gross, sym)}.` : "";
      if (!(await confirmDialog(`Mark this payroll run as paid from ${picked}?${has} This takes ${money(gross, sym)} out of that account.${short}`, { title: "Mark paid", confirmLabel: "Mark paid" }))) return;
      setPayingId(id);
      // One key per run until it is paid: retrying a failed or timed-out pay posts it once.
      const key = (payKeys.current[id] ||= idempotencyKey());
      const res = await api.postOnce<{ overdrawn?: boolean }>(`/payroll/runs/${id}/pay`, { account_id: acct.id }, key);
      delete payKeys.current[id];
      loadRuns();
      if (financeOk) api.get<any>("/cash/summary").then(setCash).catch(loadFailed("the cash summary"));
      // QA 21 Dec 2026 (M1): without balances there was no warning at all. The server says when the
      // pay took the account below zero; say so, without the amount (that's finance data).
      if (res?.overdrawn && !hasBal) await alertDialog(`Marked paid. ${picked} is now below zero. Let whoever handles the money know, so they can top it up.`, "Account below zero");
    } catch (e: any) { await alertDialog(`Could not mark paid: ${e.message}`); } finally { payingRef.current = false; setPayingId(null); }
  }
  // A draft is a preview: Confirm pay makes it final (and payable), Discard throws it away.
  async function accrueRun(id: string) {
    if (payingRef.current) return;
    payingRef.current = true;
    try {
      setPayingId(id);
      await api.post(`/payroll/runs/${id}/accrue`, {});
      loadRuns();
    } catch (e: any) { await alertDialog(`Could not confirm the pay: ${e.message}`); } finally { payingRef.current = false; setPayingId(null); }
  }
  async function discardRun(id: string) {
    if (payingRef.current) return;
    payingRef.current = true;
    try {
      if (!(await confirmDialog("Discard this draft? Nothing was posted from it, so no balance or account changes.", { title: "Discard draft", confirmLabel: "Discard draft", danger: true }))) return;
      setPayingId(id);
      await api.del(`/payroll/runs/${id}`);
      loadRuns();
    } catch (e: any) { await alertDialog(`Could not discard the draft: ${e.message}`); } finally { payingRef.current = false; setPayingId(null); }
  }
  async function voidRun(id: string) {
    if (payingRef.current) return;
    payingRef.current = true;
    try {
      const reason = await promptDialog("Why are you voiding this run? Its pay comes back off the employee's balance, and any money paid goes back into its account.", { title: "Void payroll run", confirmLabel: "Void run" });
      if (!reason?.trim()) return;
      setPayingId(id);
      await api.post(`/payroll/runs/${id}/void`, { reason: reason.trim() });
      loadRuns();
      if (financeOk) api.get<any>("/cash/summary").then(setCash).catch(loadFailed("the cash summary"));
    } catch (e: any) { await alertDialog(`Could not void the run: ${e.message}`); } finally { payingRef.current = false; setPayingId(null); }
  }

  const loadRecon = () => read<{ items: any[]; count: number }>("recon", "/finance/reconciliation", setRecon);
  const loadBalances = () => read<{ items: Balance[] }>("balances", "/cash/balances", (r) => setBalances(r.items || []));
  const loadOverview = () => {
    read<any>("summary", "/finance/reports/summary", setFin);
    read<any>("cash", "/cash/summary", setCash);
  };
  useEffect(() => {
    if (!financeOk) return;   // a payroll-only role: these are finance data it may not see
    loadOverview();
    api.get<any>("/regions/pack").then(setPack).catch(() => setPack(null));
  }, []);
  // QA low #5: money recorded on another tab (Cashboxes, Expenses, Payroll) shows when Overview
  // is opened again, not only after a page reload.
  const tabMounted = useRef(false);
  useEffect(() => {
    if (!tabMounted.current) { tabMounted.current = true; return; }   // the first load is above
    if (tab === "overview" && financeOk) loadOverview();
  }, [tab]);
  useEffect(() => {
    // Read again each time the tab opens: what was fixed elsewhere is gone from the list.
    if (tab === "reconcile") loadRecon();
    if (tab === "balances") loadBalances();
    if (tab === "payroll" && !runs && tabIds.includes("payroll")) loadRuns();
  }, [tab]);
  // Profit & loss on its default dates: first load, and again only if those dates move (Overview's
  // period arriving and differing) while none were picked.
  const pnlDefaultRange = pFromPick || pToPick ? null : `date_from=${pFrom}&date_to=${pTo}`;
  useEffect(() => {
    if (tab !== "pnl" || !pnlDefaultsReady) return;
    if (pnlLoaded.current === null || (pnlDefaultRange && pnlDefaultRange !== pnlLoaded.current)) loadPnl();
  }, [tab, pnlDefaultsReady, pnlDefaultRange]);

  const accounts: Account[] = cash?.accounts || [];
  const unconverted: Unconverted[] = cash?.unconverted || [];

  const profit: number | undefined = fin?.profit_before_tax ?? fin?.gross_profit;
  const seesProfit = can("can_see_profit");
  const accountTotal = accounts.filter((a) => !a.currency_code || a.currency_code === me?.currency_code).reduce((n, a) => n + Math.max(0, a.balance || 0), 0);
  // A figure still on its way, or one that didn't come, is a dash: never a ₹0 that looks real.
  const fig = (v: number | null | undefined) => v == null ? <span className="text-ink-tertiary">—</span> : money(v);
  const exportBooks = () => { const qs = [exFrom && `date_from=${exFrom}`, exTo && `date_to=${exTo}`].filter(Boolean).join("&"); openAuthedDoc(`/finance/export/accountant.csv${qs ? `?${qs}` : ""}`).catch(() => alertDialog("Could not export.")); };

  return (
    <Shell title="Finance">
      <Tabs label="Finance sections" className="px-6 pt-3 flex-shrink-0 !border-hairline max-sm:px-4" value={tab} onChange={setTab}
        tabs={tabIds.map((id) => ({ id, label: TAB_LABEL[id] }))} />

      {tabIds.length === 0 ? (
        <div className="flex-1 grid place-items-center p-10 text-sm text-ink-secondary">Payroll isn't on your plan, so there's nothing in Finance for your role yet.</div>
      ) : tab === "cashboxes" ? <CashPanel /> : (
      <div className="flex-1 overflow-y-auto px-6 py-5 space-y-4 max-sm:px-4">
        {tab === "overview" && (<>
          {can("can_export_accountant") && (
            <Toolbar label="For your accountant">
              <ControlButton onClick={exportBooks} icon={<M n="download" c="text-base text-ink-tertiary" />}>Export for accountant</ControlButton>
              <div className="flex items-center gap-2 max-sm:w-full">
                <DateField mode="date" value={exFrom} onChange={setExFrom} placeholder="From" className="w-36 max-sm:flex-1" />
                <span className="text-sm text-ink-tertiary">to</span>
                <DateField mode="date" value={exTo} onChange={setExTo} placeholder="To" className="w-36 max-sm:flex-1" />
              </div>
              <span className="text-label text-ink-tertiary">{exFrom || exTo ? "Only the dates you picked." : "No dates picked: this month."}</span>
            </Toolbar>
          )}
          {(failed.summary || failed.cash) && <LoadFailed what={failed.summary && failed.cash ? "the figures" : failed.cash ? "the cash accounts" : "sales and expenses"} onRetry={loadOverview} />}
          {/* Each number opens the tab that explains it. Sales and expenses are all time and profit is this
              month, and each says so, so nobody subtracts one from the other. A role without the profit
              right gets no profit from the server, so that number is left out, never ₹0. */}
          {fin?.location_name && <p className="text-label text-ink-tertiary">Sales, expenses, what's owed and profit are for {fin.location_name}. Cash and bank covers every cashbox you can see.</p>}
          <div className={`${STRIP} grid-cols-2 ${profit != null ? "md:grid-cols-3 xl:grid-cols-5" : "md:grid-cols-4"}`}>
            <Stat label="Cash and bank now" value={fig(cash?.total_cash)} onClick={() => setTab(can("can_view_cashbox") ? "cashboxes" : "balances")}
              hint={unconverted.length ? notCounted(unconverted) : undefined} />
            <Stat label="Still owed to you" value={fig(fin?.total_outstanding)} hint="Unpaid jobs and invoices" onClick={() => navigate("/invoices")} />
            <Stat label="Sales" value={fig(fin?.total_revenue)} hint="All time, after returns and refunds" onClick={seesProfit ? () => setTab("pnl") : undefined} />
            <Stat label="Expenses" value={fig(fin?.total_expenses)} hint={fin?.unconverted?.length ? `All time. ${notCounted(fin.unconverted)}` : "All time"} onClick={seesProfit ? () => setTab("pnl") : () => setTab("expenses")} />
            {profit != null && <Stat label="Profit this month" value={money(profit)} bad={profit < 0} onClick={() => setTab("pnl")} className="max-xl:col-span-2"
              hint={fin?.profit_period ? `${dayRange(fin.profit_period.date_from, fin.profit_period.date_to)}, as on Profit & loss. Before tax.` : "Before tax"} />}
          </div>
          <Panel title="Cash accounts" action={can("can_view_cashbox") && accounts.length > 0 ? <button type="button" onClick={() => setTab("cashboxes")} className={TEXT_BTN}>Open cashboxes</button> : undefined}>
            {!cash && !failed.cash && <p role="status" className="px-4 py-4 text-sm text-ink-tertiary">Loading…</p>}
            {cash && accounts.length === 0 && <div className="flex flex-col items-start gap-3 px-4 py-5 text-sm text-ink-secondary"><span>No cashboxes yet. Add your till or bank account to see what's in it.</span>{can("can_view_cashbox") && can("can_manage_accounts") && <ControlButton variant="main" onClick={() => setTab("cashboxes")} icon={<M n="add" c="text-base" />}>Cashbox</ControlButton>}</div>}
            <ul className="divide-y divide-[rgb(var(--c-hairline))]">
              {accounts.map((a) => {
                const home = !a.currency_code || a.currency_code === me?.currency_code;
                const share = home && accountTotal > 0 ? Math.max(0, a.balance || 0) / accountTotal : 0;
                return (
                  <li key={a.id} className="grid min-h-[48px] grid-cols-[minmax(0,1fr)_auto] items-center gap-4 px-4 py-2 text-sm sm:grid-cols-[minmax(0,1fr)_200px_140px]">
                    <span className="flex min-w-0 items-center gap-2.5"><M n={a.payment_option === "cash" ? "payments" : a.payment_option === "card" ? "credit_card" : "account_balance"} c="text-base text-ink-tertiary" /><span className="truncate font-medium text-ink-primary">{a.name}</span>{a.is_virtual && <Badge size="sm">Virtual</Badge>}</span>
                    <span aria-hidden className="h-1 overflow-hidden rounded-full bg-slate-200 max-sm:hidden"><span className="block h-full bg-primary" style={{ width: `${share * 100}%` }} /></span>
                    <span className={`text-right font-medium tabular-nums ${(a.balance || 0) < 0 ? "text-rose-600" : "text-ink-primary"}`}>{money(a.balance, a.currency_symbol || undefined)}</span>
                  </li>
                );
              })}
            </ul>
          </Panel>
        </>)}

        {tab === "pnl" && (
          <>
            <Toolbar label="Dates">
              <div className="flex items-center gap-2 max-sm:w-full">
                <DateField mode="date" value={pFrom} onChange={setPFrom} className="w-36 max-sm:flex-1" />
                <span className="text-sm text-ink-tertiary">to</span>
                <DateField mode="date" value={pTo} onChange={setPTo} className="w-36 max-sm:flex-1" />
              </div>
              <ControlButton variant="main" onClick={loadPnl} disabled={pnlBusy}>Update</ControlButton>
            </Toolbar>
            {failed.pnl && !pnlBusy ? <LoadFailed what="the profit and loss" onRetry={loadPnl} />
              : pnl ? <div className={`space-y-4 transition-opacity ${pnlBusy ? "opacity-60" : ""}`} aria-busy={pnlBusy}><ProfitLoss pnl={pnl} pack={pack} /></div>
              : <p role="status" className="text-sm text-ink-tertiary">Working it out…</p>}
          </>
        )}

        {tab === "expenses" && <ExpensesPanel />}

        {tab === "reconcile" && (<>
          <Toolbar>
            <ControlButton variant="main" onClick={() => setPayingOut(true)} icon={<M n="account_balance" c="text-base" />}>Record payout</ControlButton>
          </Toolbar>
          <Panel title="Needs your eyes" note={recon && !failed.recon ? `${recon.count} ${recon.count === 1 ? "issue" : "issues"}` : undefined}>
            {failed.recon ? <LoadFailed what="the check" onRetry={loadRecon} className="px-4 py-4" />
              : !recon ? <p role="status" className="px-4 py-4 text-sm text-ink-tertiary">Checking your books…</p>
              : !recon.count ? (
                <p className="flex items-center gap-2.5 px-4 py-4 text-sm text-ink-primary"><M n="check_circle" c="text-base text-emerald-600" />Nothing looks wrong. No overpaid invoices, no drawers that didn't balance, no drifted balances.</p>
              ) : (
                <ul className="divide-y divide-[rgb(var(--c-hairline))]">
                  {recon.items.map((it: any, i: number) => (
                    <li key={it.ref_id ? `${it.type}-${it.ref_id}` : i} className="flex items-start gap-3 px-4 py-3">
                      <span aria-hidden className={`mt-1.5 h-2 w-2 shrink-0 rounded-full ${it.severity === "high" ? "bg-rose-600" : "bg-amber-500"}`} />
                      <div className="min-w-0 flex-1">
                        <p className="text-sm font-medium text-ink-primary">{it.title}</p>
                        <p className="text-label text-ink-secondary">{it.detail}</p>
                      </div>
                      <span className={`shrink-0 text-label ${it.severity === "high" ? "text-rose-600" : "text-amber-800"}`}>{it.severity === "high" ? "Urgent" : "Check"}</span>
                      {it.ref_id && it.ref_type === "shift" && <button type="button" onClick={() => looked(it.ref_id)} title="You checked this drawer. It leaves the list." className={`${TEXT_BTN} w-24 shrink-0 text-right`}>Mark checked</button>}
                      {it.ref_id && ((it.ref_type === "invoice" && can("can_view_invoices")) || (it.ref_type === "supplier" && can("can_view_clients"))) && <button type="button" onClick={() => setRec({ type: it.ref_type, id: it.ref_id })} className={`${TEXT_BTN} w-24 shrink-0 text-right`}>Open</button>}
                    </li>
                  ))}
                </ul>
              )}
            <p className="border-t border-hairline px-4 py-3 text-label text-ink-tertiary">Looks for overpaid invoices, drawers that didn't balance, supplier balances that don't match their history, and card deposits that don't match what was paid out.</p>
          </Panel>
          {payingOut && <PayoutDialog onClose={() => setPayingOut(false)} onSaved={() => { setPayingOut(false); setPayoutTick((n) => n + 1); loadRecon(); }} />}
          <Payouts tick={payoutTick} onChanged={loadRecon} />
        </>)}

        {tab === "payroll" && (<>
            <PayrollCalcPanel month={month} onMonth={(m) => { monthPicked.current = true; setMonth(m); }}
              headerAction={can("can_accrue_payroll") && can("can_manage_payroll") && <ControlButton variant="main" onClick={runPayroll} disabled={runBusy} icon={<M n="save" c="text-base" />}>{runBusy ? "Running…" : "Run payroll (draft)"}</ControlButton>} />

            <section aria-label="Payroll runs" className="space-y-2.5 pt-2">
              <h2 className="text-base font-semibold text-ink-primary">Payroll runs</h2>
              <TableSheet footer={!!runs && runTotal > RUNS && <Pager sheet total={runTotal} page={runPage} pageSize={RUNS} onPage={(p) => { setRunPage(p); loadRuns(p); }} noun="payroll runs" />}>
              <table className={`${TABLE} phone-rows sm:min-w-[700px]`}>
                <thead><tr className={HEAD}><th>Period</th><th>Employee</th><th>Status</th><th>Confirmed</th><th className="text-right">Gross</th><th className="text-right">Action</th></tr></thead>
                <tbody className={BODY}>
                  {failed.runs && <RowsFailed cols={6} what="the payroll runs" onRetry={() => loadRuns()} />}
                  {!runs && !failed.runs && <SkeletonRows cols={6} rows={3} />}
                  {runs?.length === 0 && !failed.runs && <tr><td colSpan={6} className="text-ink-tertiary">No payroll runs yet. Pick the month above, then use Run payroll (draft).</td></tr>}
                  {runs?.map((r) => {
                    const paid = r.status === "paid", voided = r.status === "void", draft = r.status === "draft";
                    // Confirm pay / Discard are left out for a role without both payroll rights (like Orderry);
                    // greyed with the reason only while the month isn't over.
                    // Nobody confirms, pays or voids their own pay, except the shop's owner (the server refuses it).
                    const mine = !!me && !!r.employee_id && r.employee_id === me.id && !me.is_owner && !me.is_shop_owner;
                    const mayAccrue = can("can_accrue_payroll") && can("can_manage_payroll");
                    const accrueWhy = String(r.period_end || "").slice(0, 7) >= shopMonth ? "You can confirm this once the month is over." : null;
                    const act = "hit44 text-label font-medium hover:underline disabled:cursor-not-allowed disabled:text-ink-disabled disabled:no-underline";
                    return (
                      <tr key={r.id}>
                        <td className="p-sub whitespace-nowrap font-medium text-ink-primary">{dayRange(r.period_start, r.period_end)}</td>
                        <td className="p-main">{r.employee_name || "—"}</td>
                        <td className="p-side"><span title={voided ? r.void_reason || undefined : undefined}><Badge tone={paid ? "success" : voided ? "neutral" : "warning"} size="sm">{voided ? "Voided" : r.status === "accrued" ? "Confirmed" : sentence(r.status || "draft")}</Badge></span></td>
                        <td className="p-none whitespace-nowrap">{r.accrued_at ? fmtServerTime(r.accrued_at, { month: "short", day: "numeric", year: "numeric" }) : "—"}</td>
                        <td className="p-amt text-right tabular-nums font-medium text-ink-primary">{money(r.totals?.gross_total ?? r.gross_total)}
                          {/* QA low #2: the manual bonuses and fines join the total at Confirm pay */}
                          {draft && ((r.pending_bonuses || 0) > 0 || (r.pending_fines || 0) > 0) && <div className="text-xs font-normal text-ink-tertiary">Bonuses and fines are added when you confirm pay.</div>}</td>
                        <td className="whitespace-nowrap p-act text-right space-x-4">
                          {draft && !mine && mayAccrue && <button onClick={() => accrueRun(r.id)} disabled={!!payingId || !!accrueWhy} title={accrueWhy || undefined} className={`${act} text-primary`}>{payingId === r.id ? "Confirming…" : "Confirm pay"}</button>}
                          {draft && mayAccrue && <button onClick={() => discardRun(r.id)} disabled={!!payingId} className={`${act} text-ink-secondary`}>Discard</button>}
                          {/* QA H1: paying out or voiding needs Confirm pay; hidden for a role without it */}
                          {!draft && !mine && can("can_accrue_payroll") && !paid && !voided && <button onClick={() => markPaid(r)} disabled={!!payingId} className={`${act} text-primary`}>{payingId === r.id ? "Marking…" : "Mark paid"}</button>}
                          {!draft && !mine && can("can_accrue_payroll") && !voided && <button onClick={() => voidRun(r.id)} disabled={!!payingId} className={`${act} text-rose-600`}>Void</button>}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
              </TableSheet>
            </section>
        </>)}

        {tab === "refunds" && (
          <div className="overflow-hidden rounded-lg bg-white shadow-control">
            <VoidableList perm="can_delete_refunds" noun="refund" empty="No refunds yet." onFlash={(m) => { alertDialog(m); }}
              deletePath={(id) => `/returns/refunds/${id}`}
              load={(skip, limit) => api.get<{ items: any[]; total?: number }>(`/returns/refunds?skip=${skip}&limit=${limit}`).then((r) => ({ total: r.total, rows: (r.items || []).map((x) => ({
                id: x.id, title: x.order_number ? `Order ${x.order_number}` : "Refund", sub: [x.account_name, x.reason].filter(Boolean).join(" · "),
                amount: x.amount, created_at: x.created_at, voided_at: x.voided_at, void_reason: x.void_reason })) }))} />
          </div>
        )}

        {tab === "balances" && (<>
          <div className={`${STRIP} grid-cols-2`}>
            <Stat label="Customers owe you" value={fig(balances && owed)} hint="On their account. Unpaid jobs are on Overview." />
            <Stat label="You hold in credit" value={fig(balances && credit)} hint="Money customers can use on their next bill." />
          </div>
          <Toolbar right={<SearchBox value={balQ} onChange={setBalQ} label="Search customers" placeholder="Search name or phone…" />} />
          <TableSheet footer={balRows.length > 0 && <Pager sheet total={balRows.length} page={Math.min(finPage, balPages)} pageSize={INV_PAGE_SIZE} onPage={setFinPage} noun="customer balances" />}>
            <table className={TABLE}>
              <thead><tr className={HEAD}><th>Customer</th><th>Phone</th><th className="text-right">Balance</th></tr></thead>
              <tbody className={BODY}>
                {failed.balances && <RowsFailed cols={3} what="customer balances" onRetry={loadBalances} />}
                {!balances && !failed.balances && <SkeletonRows cols={3} />}
                {balances && !failed.balances && balRows.length === 0 && (balances.length
                  ? <TableEmpty cols={3} icon={<M n="search_off" c="text-lg" />} title="No customers match" body="Try another name or phone number." />
                  : <TableEmpty cols={3} icon={<M n="check_circle" c="text-lg" />} title="Everyone is settled up" body="A customer shows here when they owe you, or when you hold money for them." />)}
                {pageBal.map((b) => { const bv = balanceView(b.balance); return (
                  <tr key={b.id} {...(can("can_view_clients") ? clickableRow(() => setRec({ type: "client", id: b.id })) : {})} className={can("can_view_clients") ? "cursor-pointer hover:bg-slate-50" : undefined}>
                    <td className="font-medium text-ink-primary">{b.name}</td>
                    <td className="whitespace-nowrap tabular-nums">{b.phone || "—"}</td>
                    <td className="whitespace-nowrap text-right"><span className="mr-2 text-label text-ink-tertiary">{bv.label}</span><span className={`font-medium tabular-nums ${bv.className}`}>{money(bv.amount)}</span></td>
                  </tr>
                ); })}
              </tbody>
            </table>
          </TableSheet>
        </>)}
      </div>
      )}
      {rec?.type === "invoice" && <InvoiceDrawer id={rec.id} onClose={closeRec} onChanged={loadRecon} />}
      {rec?.type === "client" && <ClientDrawer clientId={rec.id} onClose={closeRec} />}
      {rec?.type === "supplier" && <Drawer label="Supplier" title="Supplier" size="form" onClose={closeRec} footer={<ControlButton onClick={closeRec}>Close</ControlButton>}><SupplierPanel supplierId={rec.id} onSaved={loadRecon} /></Drawer>}
    </Shell>
  );
}
