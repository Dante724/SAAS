import SkeletonRows from "../../components/SkeletonRows";
import PageSummary, { type SummaryStat } from "../../components/PageSummary";
import { useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import Shell, { M } from "../../components/Shell";
import Tabs from "../../components/Tabs";
import DateField from "../../components/DateField";
import { api, idempotencyKey, openAuthedDoc } from "../../api/client";
import Pager from "../../components/Pager";
import { money } from "../orders/types";
import { btnGhost, btnPrimary } from "../invoices/billing";
import { fmtDay, fmtServerTime } from "../../lib/serverTime";
import { balanceView } from "../../lib/balance";
import { alertDialog, confirmDialog, promptDialog, selectDialog } from "../../lib/dialog";
import { isoDate, isoMonth } from "../../lib/localDate";
import { shopToday, useShopClock } from "../../lib/shopTime";
import { useMe, hasFeature, PAYROLL_PERMS } from "../../context/Me";
import CashPanel from "../cash/CashPanel";
import VoidableList from "../../components/VoidableList";
import PayrollCalcPanel from "./PayrollCalcPanel";
import ExpensesPanel from "./ExpensesPanel";
import { loadFailed } from "../../lib/notice";
import { Badge } from "../../components/Card";
import { theadRowClass } from "../../components/Table";
import { needsPermission } from "../../components/permissionText";

type Tab = "cashboxes" | "overview" | "pnl" | "expenses" | "reconcile" | "balances" | "refunds" | "payroll";
type Account = { id: string; name?: string; balance?: number; payment_option?: string; is_virtual?: boolean; currency_code?: string | null; currency_symbol?: string | null };
type Unconverted = { code: string; symbol: string; amount: number };
type Balance = { id: string; name?: string; phone?: string; balance?: number };

// P2-07: a note the P&L marks on one of its lines ("†" on Net revenue when sale income was
// moved to another category by hand).
export type PnlFootnote = { marker: string; applies_to: string; text: string };
export const revenueMarks = (pnl: { footnotes?: PnlFootnote[] } | null) => (pnl?.footnotes || []).filter((f) => f.applies_to === "revenue");

// A raw API value ("high", "draft") as a sentence-case label ("High", "Draft").
const sentence = (s?: string | null) => { const t = String(s || "").replace(/[_-]+/g, " ").trim().toLowerCase(); return t ? t[0].toUpperCase() + t.slice(1) : ""; };
// "Oct 1 – Oct 31, 2026": a date range in the app's one date format, the year said once when shared.
export function dayRange(from?: string | null, to?: string | null): string {
  const a = fmtDay(from), b = fmtDay(to);
  if (!a || !b) return a || b || "—";
  return `${from?.slice(0, 4) === to?.slice(0, 4) ? a.replace(/,? \d{4}$/, "") : a} – ${b}`;
}

/** The Finance tabs this role can use. A role with payroll rights but no finance right (a
 *  bookkeeper who only runs payroll) gets just Payroll; the rest are left out, as in Settings.
 *  Payroll needs its own rights even with the finance right: it shows everyone's pay (QA H1). */
export function financeTabs(can: (code?: string) => boolean, payrollOn: boolean): Tab[] {
  const payroll: Tab[] = payrollOn && PAYROLL_PERMS.every((c) => can(c)) ? ["payroll"] : [];
  if (!can("can_view_finance")) return payroll;
  return [...(can("can_view_cashbox") ? ["cashboxes" as Tab] : []), "overview", "pnl", "expenses", "reconcile", "balances", "refunds", ...payroll];
}
const TAB_LABEL: Record<Tab, string> = { cashboxes: "Cashboxes", overview: "Overview", pnl: "Profit & loss", expenses: "Expenses",
  reconcile: "Reconcile", balances: "Customer balances", refunds: "Refunds", payroll: "Payroll" };

export default function FinanceHub({ initialTab }: { initialTab?: Tab } = {}) {
  const { can, me } = useMe();
  const navigate = useNavigate();
  const tabIds = financeTabs(can, hasFeature(me, "payroll"));
  const financeOk = can("can_view_finance");
  const [pickedTab, setTab] = useState<Tab>(initialTab || (financeOk ? "overview" : "payroll"));
  // A tab this role can't use (an old link, or payroll off on the plan) falls back to the first it can.
  const tab: Tab = tabIds.includes(pickedTab) ? pickedTab : tabIds[0] ?? pickedTab;
  const [exFrom, setExFrom] = useState("");   // accountant export range (blank = current month)
  const [exTo, setExTo] = useState("");
  const INV_PAGE_SIZE = 50;
  const payoutKey = useRef(idempotencyKey());
  async function recordPayout() {
    const gross = await promptDialog("Payout gross amount (total card/online sales in this deposit)");
    if (gross == null) return;
    const g = parseFloat(gross); if (!isFinite(g)) { await alertDialog("Enter a valid amount."); return; }
    const fee = await promptDialog("Processing fee withheld (blank = 0)");
    if (fee == null) return;
    const ref = await promptDialog("Reference (optional — payout ID from your statement)");
    try {
      // One key per payout, kept until it goes through: a retry after a failure or a timeout is
      // recorded once by the server; the next payout gets a new key.
      await api.postOnce("/finance/payouts", { gross_amount: g, fee_amount: parseFloat(fee || "0") || 0, reference: ref || undefined }, payoutKey.current);
      payoutKey.current = idempotencyKey();
      const r = await api.get<{ items: any[]; count: number }>("/finance/reconciliation"); setRecon(r);
    } catch { await alertDialog("Could not record payout."); }
  }
  const [fin, setFin] = useState<any>(null);
  const [cash, setCash] = useState<any>(null);
  const [balances, setBalances] = useState<Balance[] | null>(null);
  const [runs, setRuns] = useState<any[] | null>(null);
  const [runBusy, setRunBusy] = useState(false);
  const [month, setMonth] = useState<string>(() => isoMonth());
  // "The month is over" goes by the shop's clock (the browser's until the shop's timezone loads).
  const { tz: shopTz, failed: shopClockFailed } = useShopClock();
  const shopMonth = shopTz ? shopToday(shopTz).slice(0, 7) : isoMonth();
  const [pack, setPack] = useState<any>(null);
  const [pnl, setPnl] = useState<any>(null);
  const [pnlBusy, setPnlBusy] = useState(false);
  const [recon, setRecon] = useState<{ items: any[]; count: number } | null>(null);
  // Finance list pagination — 50/page, reset to 1 when the tab changes.
  const [finPage, setFinPage] = useState(1);
  useEffect(() => { setFinPage(1); }, [tab]);
  const balPages = Math.max(1, Math.ceil((balances?.length ?? 0) / INV_PAGE_SIZE));
  const pageBal = (balances || []).slice((Math.min(finPage, balPages) - 1) * INV_PAGE_SIZE, Math.min(finPage, balPages) * INV_PAGE_SIZE);
  // QA 2026-12-18 M2: Profit & loss opens on this month so far on the shop's clock (the browser's
  // only if the shop's timezone can't be loaded), as soon as that clock is known. When Overview's
  // period from the server arrives and differs, it moves to that, unless dates were picked.
  const [pFromPick, setPFrom] = useState("");
  const [pToPick, setPTo] = useState("");
  const shopNow = shopTz ? shopToday(shopTz) : isoDate();
  const pFrom = pFromPick || fin?.profit_period?.date_from || `${shopNow.slice(0, 7)}-01`;
  const pTo = pToPick || fin?.profit_period?.date_to || shopNow;
  const pnlDefaultsReady = !!fin?.profit_period || !!shopTz || shopClockFailed;
  const pnlLoaded = useRef<string | null>(null);   // the range last asked for; a newer ask wins
  const cur = (n?: number) => money(n, undefined, true);   // same formatter as Overview
  async function loadPnl() {
    const range = `date_from=${pFrom}&date_to=${pTo}`;
    pnlLoaded.current = range;
    setPnlBusy(true);
    try { const r = await api.get<any>(`/finance/pnl?${range}`); if (pnlLoaded.current === range) setPnl(r); }
    catch { if (pnlLoaded.current === range) setPnl(null); } finally { if (pnlLoaded.current === range) setPnlBusy(false); }
  }
  const loadRuns = () => api.get<{ items: any[] }>("/payroll/runs").then((r) => setRuns(r.items || [])).catch(() => setRuns([]));
  // Refs block a second click that lands before React re-renders the disabled button.
  const runBusyRef = useRef(false);
  async function runPayroll() {
    if (runBusyRef.current) return;
    runBusyRef.current = true; setRunBusy(true);
    try {
      const [y, m] = month.split("-").map(Number);
      const end = new Date(y, m, 0).getDate();
      // Drafts the whole team for the month; the single-run endpoint needs an employee.
      await api.post("/payroll/run-all", { period_start: `${month}-01`, period_end: `${month}-${String(end).padStart(2, "0")}`, draft: true });
      loadRuns();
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
      const labels = tills.map((a, i) => `${a.name || "Account"}${tills.findIndex((b) => b.name === a.name) !== i ? ` (${i + 1})` : ""}`);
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

  const loadOverview = () => {
    api.get<any>("/finance/reports/summary").then(setFin).catch(() => setFin({}));
    api.get<any>("/cash/summary").then(setCash).catch(() => setCash({ accounts: [] }));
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
    if (tab === "reconcile" && !recon) api.get<{ items: any[]; count: number }>("/finance/reconciliation").then(setRecon).catch(() => setRecon({ items: [], count: 0 }));
    if (tab === "balances" && !balances) api.get<{ items: Balance[] }>("/cash/balances").then((r) => setBalances(r.items || [])).catch(() => setBalances([]));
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
  // Each KPI jumps to the Finance tab that explains it; Outstanding opens the Invoices page.
  const kpiStats: SummaryStat[] = [
    // Foreign tills are converted with their stored rate on the server; one with no rate is
    // left out of the total and named here, never counted as home money.
    { label: "Cash and bank now", value: money(cash?.total_cash),
      hint: unconverted.length ? `Not included, no exchange rate: ${unconverted.map((u) => money(u.amount, u.symbol)).join(", ")}. Add a rate in Settings › Currencies.` : undefined,
      onClick: () => setTab(can("can_view_cashbox") ? "cashboxes" : "balances") },
    // Sales and expenses are all time, profit is this month: each card says which, so sales minus
    // expenses isn't read as the profit.
    { label: "Sales", value: money(fin?.total_revenue), hint: "All time, after returns and refunds", onClick: () => setTab("pnl") },
    { label: "Still owed to you", value: money(fin?.total_outstanding), onClick: () => navigate("/invoices") },
    { label: "Expenses", value: money(fin?.total_expenses), hint: "All time", onClick: () => setTab("pnl") },
    // The P&L's profit (after cost of parts, expenses and fees) for this month so far, the days named.
    { label: "Profit this month", value: money(profit), tone: (profit || 0) < 0 ? "bad" : undefined,
      hint: fin?.profit_period ? `${dayRange(fin.profit_period.date_from, fin.profit_period.date_to)}, as on Profit & loss. Before tax.` : "Before tax",
      onClick: () => setTab("pnl") },
  ];

  return (
    <Shell title="Finance">
      <Tabs label="Finance sections" className="px-6 pt-3 bg-white/40 flex-shrink-0" value={tab} onChange={setTab}
        tabs={tabIds.map((id) => ({ id, label: TAB_LABEL[id] }))} />

      {tabIds.length === 0 ? (
        <div className="flex-1 grid place-items-center p-10 text-sm text-ink-secondary">Payroll isn't on your plan, so there's nothing in Finance for your role yet.</div>
      ) : tab === "cashboxes" ? <CashPanel /> : (
      <div className="flex-1 overflow-y-auto px-6 py-5 space-y-4">
        {tab === "overview" && (<>
          {can("can_export_accountant") && (
            <div className="space-y-2.5">
              <div><h3 className="text-sm font-bold text-ink-primary">For your accountant</h3><p className="text-xs text-ink-tertiary">Pick dates to export a period.</p></div>
              <div className="flex items-center gap-1.5 flex-wrap">
                <button onClick={() => { const qs = [exFrom && `date_from=${exFrom}`, exTo && `date_to=${exTo}`].filter(Boolean).join("&"); openAuthedDoc(`/finance/export/accountant.csv${qs ? `?${qs}` : ""}`).catch(() => alertDialog("Could not export.")); }} className={btnGhost}><M n="download" c="text-sm" />Export for accountant</button>
                <DateField mode="date" value={exFrom} onChange={setExFrom} placeholder="From" className="w-36" />
                <span className="text-ink-tertiary text-xs">→</span>
                <DateField mode="date" value={exTo} onChange={setExTo} placeholder="To" className="w-36" />
              </div>
            </div>
          )}
          <PageSummary stats={kpiStats} />
          <div className="bg-white rounded-2xl border border-slate-200/90 shadow-clay-card overflow-hidden">
            <div className="p-3.5 border-b border-slate-100 text-xs font-bold text-ink-primary ">Cash accounts</div>
            <div className="divide-y divide-slate-100">
              {accounts.length === 0 && <div className="p-6 text-xs text-ink-tertiary flex flex-col items-start gap-3"><span>No cash accounts yet. Add your till or bank account to see what's in it.</span>{can("can_view_cashbox") && <button onClick={() => setTab("cashboxes")} className={btnPrimary}><M n="add" c="text-sm" />Add a cashbox</button>}</div>}
              {accounts.map((a) => (
                <div key={a.id} className="px-5 py-3 flex items-center justify-between text-xs">
                  <div className="flex items-center gap-2.5"><div className="w-8 h-8 rounded-lg bg-blue-50 text-primary flex items-center justify-center"><M n={a.payment_option === "cash" ? "payments" : a.payment_option === "card" ? "credit_card" : "account_balance"} c="text-sm" /></div><span className="font-bold text-ink-primary">{a.name}</span>{a.is_virtual && <span className="text-xs px-1.5 py-0.5 rounded bg-slate-100 text-ink-tertiary font-bold ">Virtual</span>}</div>
                  <span className="tabular-nums font-bold text-ink-primary">{money(a.balance, a.currency_symbol || undefined)}</span>
                </div>
              ))}
            </div>
          </div>
        </>)}

        {tab === "pnl" && (
          <>
            <div className="bg-white rounded-2xl border border-slate-200/90 shadow-clay-sm p-3.5 space-y-2.5">
              <div className="flex items-baseline gap-3 flex-wrap">
                <h3 className="text-sm font-bold text-ink-primary">Profit &amp; loss</h3>
                <span className="text-xs text-ink-tertiary">Did the shop make money?</span>
              </div>
              <div className="flex items-center gap-2 text-xs flex-wrap">
                <DateField mode="date" value={pFrom} onChange={setPFrom} className="w-36" />
                <span className="text-ink-tertiary">→</span>
                <DateField mode="date" value={pTo} onChange={setPTo} className="w-36" />
                <button onClick={loadPnl} className={btnPrimary}>Update</button>
              </div>
            </div>
            {pnlBusy && <div className="p-8 text-xs text-ink-tertiary text-center">Calculating…</div>}
            {!pnlBusy && pnl && (
              <>
                <div className={`rounded-2xl border shadow-clay-card p-5 ${pnl.net_profit >= 0 ? "bg-emerald-50/60 border-emerald-200" : "bg-rose-50/60 border-rose-200"}`}>
                  <p className="text-xs font-bold text-ink-tertiary">Net profit {pnl.net_profit >= 0 ? "(you made money)" : "(you're in the red)"}</p>
                  <p className={`text-3xl font-bold tabular-nums ${pnl.net_profit >= 0 ? "text-emerald-700" : "text-rose-700"}`}>{cur(pnl.net_profit)}</p>
                  <p className="text-xs text-ink-tertiary mt-1">Net margin {pnl.net_margin_pct}% · {pnl.invoice_count} invoices · {dayRange(pnl.date_from, pnl.date_to)}</p>
                </div>
                <div className="bg-white rounded-2xl border border-slate-200/90 shadow-clay-card p-4 text-xs text-ink-secondary max-w-2xl">
                  <div className="flex justify-between py-1.5 border-b border-slate-100"><span>Net revenue{revenueMarks(pnl).map((f) => <sup key={f.marker} className="ml-0.5 font-bold text-primary" aria-label="See note below">{f.marker}</sup>)}</span><span className="tabular-nums font-semibold text-ink-primary">{cur(pnl.revenue)}</span></div>
                  <div className="flex justify-between py-1.5 border-b border-slate-100"><span>− Cost of parts (COGS)</span><span className="tabular-nums text-rose-600">−{cur(pnl.cogs)}</span></div>
                  <div className="flex justify-between py-1.5 border-b border-slate-100 font-bold text-ink-primary"><span>= Gross profit</span><span className="tabular-nums">{cur(pnl.gross_profit)} <span className="text-xs text-ink-tertiary">({pnl.gross_margin_pct}%)</span></span></div>
                  <div className="flex justify-between py-1.5 border-b border-slate-100"><span>− Operating expenses</span><span className="tabular-nums text-rose-600">−{cur(pnl.opex)}</span></div>
                  <div className="flex justify-between py-1.5 border-b border-slate-100"><span>− Processing fees (card/online)</span><span className="tabular-nums text-rose-600">−{cur(pnl.fees)}</span></div>
                  <div className="flex justify-between py-2 font-bold text-sm text-ink-primary"><span>= Net profit</span><span className={`tabular-nums ${pnl.net_profit >= 0 ? "text-emerald-700" : "text-rose-700"}`}>{cur(pnl.net_profit)}</span></div>
                  <div className="flex justify-between pt-2 mt-1 border-t border-slate-100 text-ink-tertiary"><span>Tax collected (not counted as revenue)</span><span className="tabular-nums">{cur(pnl.tax_collected)}</span></div>
                  {(pnl.footnotes || []).map((f: PnlFootnote) => <p key={f.marker} className="mt-2 text-xs text-ink-secondary" data-testid="pnl-footnote"><span className="font-bold text-primary mr-1">{f.marker}</span>{f.text}</p>)}
                  <p className="mt-2 text-xs text-ink-tertiary">Revenue is accrual (issued invoices); expenses are cash-basis for the period.{pack?.region ? ` Region: ${String(pack.region).toUpperCase()} · ${pack.currency_code}` : ""}</p>
                </div>
              </>
            )}
            {!pnlBusy && !pnl && <div className="p-8 text-xs text-ink-tertiary text-center">No data for this period.</div>}
          </>
        )}

        {tab === "expenses" && <ExpensesPanel />}

        {tab === "reconcile" && (
          <div className="space-y-3">
            <div className="flex items-center gap-2">
              <h3 className="text-base font-bold text-ink-primary">Needs your eyes</h3>
              {recon && <Badge tone={recon.count ? "danger" : "success"} size="sm">{recon.count} {recon.count === 1 ? "issue" : "issues"}</Badge>}
            </div>
            <button onClick={recordPayout} className={btnGhost}><M n="account_balance" c="text-sm" />Record payout</button>
            <p className="text-xs text-ink-tertiary max-w-2xl">We scan your books for money problems you'd otherwise miss — overpaid invoices, drawers that didn't balance, supplier balances that drifted from their ledger, and card deposits that don't match what your processor paid out. Review each one instead of reconciling by hand.</p>
            {!recon && <div className="p-8 text-xs text-ink-tertiary text-center">Scanning…</div>}
            {recon && !recon.count && (
              <div className="bg-emerald-50/60 border border-emerald-200 rounded-2xl p-8 text-center">
                <M n="verified" c="text-3xl text-emerald-600" />
                <div className="text-sm font-bold text-emerald-800 mt-1">Your books are clean</div>
                <div className="text-xs text-emerald-700/80">No overpayments, unbalanced drawers, or drifted balances.</div>
              </div>
            )}
            {recon && recon.items.map((it: any, i: number) => (
              <div key={i} className="bg-white rounded-xl border border-slate-200/90 shadow-clay-sm p-4 flex items-start gap-3">
                <div className={`w-9 h-9 rounded-lg flex items-center justify-center shrink-0 ${it.severity === "high" ? "bg-rose-50 text-rose-600" : "bg-amber-50 text-amber-600"}`}>
                  <M n={it.type === "double_paid" ? "paid" : it.type === "drawer_unbalanced" ? "point_of_sale" : "sync_problem"} c="text-lg" />
                </div>
                <div className="min-w-0 flex-1">
                  <div className="flex items-center gap-2"><h4 className="text-sm font-bold text-ink-primary">{it.title}</h4>
                    <span className={`text-xs px-1.5 py-0.5 rounded font-bold  ${it.severity === "high" ? "bg-rose-100 text-rose-700" : "bg-amber-100 text-amber-700"}`}>{sentence(it.severity)}</span></div>
                  <p className="text-xs text-ink-secondary mt-0.5">{it.detail}</p>
                </div>
              </div>
            ))}
          </div>
        )}


        {tab === "payroll" && (
          <div className="space-y-3">
            <PayrollCalcPanel month={month} onMonth={setMonth}
              headerAction={can("can_accrue_payroll") && can("can_manage_payroll") && <button onClick={runPayroll} disabled={runBusy} className={btnPrimary}><M n="save" c="text-sm" />{runBusy ? "Running…" : "Run payroll (draft)"}</button>} />

            <div className="bg-white rounded-2xl border border-slate-200/90 shadow-clay-card overflow-hidden">
              <div className="p-3.5 border-b border-slate-100 text-xs font-bold text-ink-primary ">Payroll runs</div>
              <table className="w-full text-left border-collapse text-xs">
                <thead><tr className={theadRowClass}>
                  <th className="py-3 px-4">Period</th><th className="py-3 px-4">Employee</th><th className="py-3 px-4">Status</th><th className="py-3 px-4 text-right">Gross</th><th className="py-3 px-4">Confirmed</th><th className="py-3 px-4 text-right">Action</th>
                </tr></thead>
                <tbody className="divide-y divide-slate-100 font-medium text-ink-secondary">
                  {!runs && <SkeletonRows cols={6} />}
                  {runs?.length === 0 && <tr><td colSpan={6} className="py-6 px-4 text-ink-tertiary">No payroll runs yet — use “Run payroll (draft)”.</td></tr>}
                  {runs?.map((r) => {
                    const paid = r.status === "paid";
                    const voided = r.status === "void";
                    const draft = r.status === "draft";
                    // Greyed with the reason, never hidden: the role can't confirm pay, or the month isn't over.
                    const accrueWhy = !can("can_accrue_payroll") ? needsPermission("Confirm pay")
                      : !can("can_manage_payroll") ? needsPermission("Manage payroll")
                      : String(r.period_end || "").slice(0, 7) >= shopMonth ? "You can confirm this once the month is over." : null;
                    return (
                      <tr key={r.id} className="hover:bg-blue-50/30">
                        <td className="py-2.5 px-4 font-semibold text-ink-primary">{dayRange(r.period_start, r.period_end)}</td>
                        <td className="py-2.5 px-4">{r.employee_name || "—"}</td>
                        <td className="py-2.5 px-4"><span title={voided ? r.void_reason || undefined : undefined}><Badge tone={paid ? "success" : voided ? "neutral" : "warning"} size="sm">{voided ? "Voided" : sentence(r.status || "draft")}</Badge></span></td>
                        <td className="py-2.5 px-4 text-right tabular-nums font-bold text-ink-primary">{money(r.totals?.gross_total ?? r.gross_total)}
                          {/* QA low #2: the manual bonuses and fines join the total at Confirm pay */}
                          {draft && ((r.pending_bonuses || 0) > 0 || (r.pending_fines || 0) > 0) && <div className="mt-0.5 text-xs font-normal text-ink-tertiary">Bonuses and fines are added when you confirm pay.</div>}</td>
                        <td className="py-2.5 px-4 text-ink-tertiary">{r.accrued_at ? fmtServerTime(r.accrued_at, { month: "short", day: "numeric", year: "numeric" }) : "—"}</td>
                        <td className="py-2.5 px-4 text-right space-x-3">
                          {draft && <button onClick={() => accrueRun(r.id)} disabled={!!payingId || !!accrueWhy} title={accrueWhy || undefined} className="text-primary font-semibold hover:underline disabled:text-ink-placeholder disabled:no-underline disabled:cursor-not-allowed">{payingId === r.id ? "Confirming…" : "Confirm pay"}</button>}
                          {draft && <button onClick={() => discardRun(r.id)} disabled={!!payingId || !can("can_accrue_payroll") || !can("can_manage_payroll")} title={!can("can_accrue_payroll") ? needsPermission("Confirm pay") : !can("can_manage_payroll") ? needsPermission("Manage payroll") : undefined} className="text-ink-secondary font-semibold hover:underline disabled:text-ink-placeholder disabled:no-underline disabled:cursor-not-allowed">Discard</button>}
                          {/* QA H1: paying out or voiding needs Confirm pay; greyed with the reason, never hidden */}
                          {!draft && !paid && !voided && <button onClick={() => markPaid(r)} disabled={!!payingId || !can("can_accrue_payroll")} title={!can("can_accrue_payroll") ? needsPermission("Confirm pay") : undefined} className="text-primary font-semibold hover:underline disabled:text-ink-placeholder disabled:no-underline disabled:cursor-not-allowed">{payingId === r.id ? "Marking…" : "Mark paid"}</button>}
                          {!draft && !voided && <button onClick={() => voidRun(r.id)} disabled={!!payingId || !can("can_accrue_payroll")} title={!can("can_accrue_payroll") ? needsPermission("Confirm pay") : undefined} className="text-rose-600 font-semibold hover:underline disabled:text-ink-placeholder disabled:no-underline disabled:cursor-not-allowed">Void</button>}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </div>
        )}

        {tab === "refunds" && (
          <div className="bg-white rounded-2xl border border-slate-200/90 shadow-clay-card overflow-hidden">
            <VoidableList perm="can_delete_refunds" noun="refund" empty="No refunds yet." onFlash={(m) => { alertDialog(m); }}
              deletePath={(id) => `/returns/refunds/${id}`}
              load={() => api.get<{ items: any[] }>("/returns/refunds").then((r) => (r.items || []).map((x) => ({
                id: x.id, title: x.order_number ? `Order ${x.order_number}` : "Refund", sub: [x.account_name, x.reason].filter(Boolean).join(" · "),
                amount: x.amount, created_at: x.created_at, voided_at: x.voided_at, void_reason: x.void_reason })))} />
          </div>
        )}

        {tab === "balances" && (
          <div className="bg-white rounded-2xl border border-slate-200/90 shadow-clay-card overflow-hidden">
            <table className="w-full text-left border-collapse text-xs">
              <thead><tr className={theadRowClass}>
                <th className="py-3 px-4">Customer</th><th className="py-3 px-4">Phone</th><th className="py-3 px-4 text-right">Balance</th>
              </tr></thead>
              <tbody className="divide-y divide-slate-100 font-medium text-ink-secondary">
                {!balances && <SkeletonRows cols={3} />}
                {balances?.length === 0 && <tr><td colSpan={3} className="py-6 px-4 text-ink-tertiary">Everyone is settled up.</td></tr>}
                {pageBal.map((b) => (
                  <tr key={b.id} className="hover:bg-blue-50/30">
                    <td className="py-2.5 px-4 font-bold text-ink-primary">{b.name}</td>
                    <td className="py-2.5 px-4 tabular-nums">{b.phone || "—"}</td>
                    {(() => { const bv = balanceView(b.balance); return <td className={`py-2.5 px-4 text-right tabular-nums font-bold ${bv.className}`}>{bv.label} {money(bv.amount)}</td>; })()}
                  </tr>
                ))}
              </tbody>
            </table>
            {balances && balances.length > 0 && <Pager total={balances.length} page={Math.min(finPage, balPages)} pageSize={INV_PAGE_SIZE} onPage={setFinPage} noun="customer balances" />}
          </div>
        )}
      </div>
      )}
    </Shell>
  );
}
