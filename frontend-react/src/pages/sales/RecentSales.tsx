// Every sale, newest first: a strip of counts that filters the list, and the sale itself in a drawer.
import { useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";
import ControlButton from "../../components/ControlButton";
import TeklySelect from "../../components/TeklySelect";
import DateField from "../../components/DateField";
import Pager from "../../components/Pager";
import SkeletonRows from "../../components/SkeletonRows";
import CardPaymentsList from "../../components/CardPaymentsList";
import { TableEmpty } from "../../components/EmptyState";
import { Badge } from "../../components/Card";
import { M } from "../../components/Shell";
import { BODY, HEAD, RowsFailed, SearchBox, TABLE, TableSheet, Toolbar } from "../../components/Sheet";
import { Panel, STRIP } from "../timesheets/parts";
import { useDebounced, useServerPage } from "../../hooks/useServerPage";
import { clickableRow } from "../../lib/clickable";
import { fmtDay } from "../../lib/serverTime";
import { fmtAt, shopToday, toShopWall, useShopTz } from "../../lib/shopTime";
import { isoDate } from "../../lib/localDate";
import SaleDrawer from "./SaleDrawer";
import { cash, paidBy, saleState, type SaleRow } from "./types";

type Summary = { count: number; paid: number; unpaid: number; refunds: number; deleted: number; amount?: number; due?: number; refunded?: number };
const back = (day: string, n: number) => { const d = new Date(`${day}T12:00:00Z`); d.setUTCDate(d.getUTCDate() - n); return d.toISOString().slice(0, 10); };
const COLS = 8;
const CLOCK: Intl.DateTimeFormatOptions = { hour: "numeric", minute: "2-digit" };

export default function RecentSales({ onNew, onFlash, readerOk }: { onNew: () => void; onFlash: (m: string) => void; readerOk: boolean }) {
  const tz = useShopTz();
  const today = tz ? shopToday(tz) : isoDate();
  const periods: Record<string, [string, string]> = { today: [today, today], yesterday: [back(today, 1), back(today, 1)], week: [back(today, 6), today], month: [`${today.slice(0, 7)}-01`, today] };
  // The filters live in the address, so Back, a reload and a shared link show the same list.
  const [sp, setSp] = useSearchParams();
  const at = (k: string) => sp.get(k) || "";
  const put = (next: Record<string, string>) => setSp((old) => { const p = new URLSearchParams(old); for (const [k, v] of Object.entries(next)) if (v) p.set(k, v); else p.delete(k); return p; }, { replace: true });
  const status = at("status"), from = at("from"), to = at("to"), seller = at("seller"), open = at("sale");
  const [q, setQ] = useState(at("q"));
  const words = useDebounced(q.trim());
  useEffect(() => { if (words !== at("q")) put({ q: words }); }, [words]);   // eslint-disable-line react-hooks/exhaustive-deps
  const [custom, setCustom] = useState(false);
  const period = custom ? "custom" : !from && !to ? "" : Object.keys(periods).find((k) => periods[k][0] === from && periods[k][1] === to) || "custom";
  const list = useServerPage<SaleRow, { summary?: Summary; sellers?: { id: string; name: string }[] }>("/sales", { q: words, status: status || "live", date_from: from, date_to: to, seller_id: seller });
  const [tick, setTick] = useState(0);
  const sum = list.extra?.summary, sellers = list.extra?.sellers || [];
  const filtered = !!(words || status || from || to || seller);
  const cell = (id: string, label: string, n: number | undefined, note?: string) => (
    <button type="button" aria-pressed={status === id} onClick={() => put({ status: status === id ? "" : id })} title={id && status === id ? "Click again to show all" : undefined}
      className={`min-w-0 px-4 pb-3.5 pt-3 text-left transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-primary/40 max-sm:px-3 max-sm:pb-2.5 max-sm:pt-2 max-sm:first:col-span-2 ${status === id ? "bg-blue-50 shadow-[inset_0_2px_0_rgb(var(--c-primary-text))]" : "bg-white hover:bg-slate-50"}`}>
      <span className={`block truncate text-label ${status === id ? "font-medium text-primary" : "text-ink-tertiary"}`}>{label}</span>
      <span className="mt-0.5 flex flex-wrap items-baseline justify-between gap-x-3">
        <span className="whitespace-nowrap text-lg font-semibold tabular-nums text-ink-primary">{n ?? "\u00a0"}</span>
        {note && <span className="whitespace-nowrap text-xs tabular-nums text-ink-tertiary">{note}</span>}
      </span>
    </button>
  );
  // the day as the work orders show it, on the shop's clock
  const day = (iso?: string | null) => fmtDay(tz && iso ? toShopWall(iso, tz)?.slice(0, 10) : iso);
  const money = (n?: number) => (n ? cash(n) : undefined);
  const th = (label: string, cls = "") => <th scope="col" className={cls}>{label}</th>;
  return (
    <div className="space-y-4">
      <Toolbar>
        <ControlButton variant="main" aria-label="New sale" className="max-sm:h-11" onClick={onNew} icon={<M n="add" c="text-base" />}>Sale</ControlButton>
        {/* On phones the box dissolves: the button and the day share a row, the seller and the search the next. */}
        <div className="ml-auto flex flex-wrap items-center gap-2.5 max-sm:contents">
          {period === "custom" && <div className="flex gap-2.5 max-sm:order-1 max-sm:w-full">
            <div className="w-[150px] max-sm:min-w-0 max-sm:flex-1"><DateField value={from} onChange={(v) => put({ from: v })} label="From" placeholder="From" max={to || undefined} /></div>
            <div className="w-[150px] max-sm:min-w-0 max-sm:flex-1"><DateField value={to} onChange={(v) => put({ to: v })} label="To" placeholder="To" min={from || undefined} /></div>
          </div>}
          <div className="w-36 max-sm:min-w-0 max-sm:flex-1"><TeklySelect aria-label="Period" value={period} className="glass-input w-full"
            onChange={(e) => { const p = e.target.value; setCustom(p === "custom"); if (p !== "custom") put(p ? { from: periods[p][0], to: periods[p][1] } : { from: "", to: "" }); }}>
            <option value="">Any day</option><option value="today">Today</option><option value="yesterday">Yesterday</option><option value="week">Last 7 days</option><option value="month">This month</option><option value="custom">Pick dates</option>
          </TeklySelect></div>
          <div className="flex gap-2.5 max-sm:order-2 max-sm:w-full">
            {(sellers.length > 1 || seller) && <div className="w-36 max-sm:w-[124px] max-sm:shrink-0"><TeklySelect aria-label="Sold by" value={seller} onChange={(e) => put({ seller: e.target.value })} className="glass-input w-full">
              <option value="">Everyone</option>{sellers.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
            </TeklySelect></div>}
            <div className="max-sm:min-w-0 max-sm:flex-1"><SearchBox value={q} onChange={setQ} label="Search sales" placeholder="Number, customer or item" /></div>
          </div>
        </div>
      </Toolbar>
      <div className={`${STRIP} grid-cols-2 sm:grid-cols-5`} role="group" aria-label="Filter sales">
        {cell("", "All sales", sum?.count, money(sum?.amount))}
        {cell("paid", "Paid", sum?.paid)}
        {cell("unpaid", "Not paid", sum?.unpaid, money(sum?.due))}
        {cell("refunded", "Refunded", sum?.refunds, money(sum?.refunded))}
        {cell("deleted", "Deleted", sum?.deleted)}
      </div>
      <TableSheet footer={!list.err && list.total > 0 && <Pager total={list.total} page={list.page} pageSize={list.pageSize} onPage={list.setPage} noun="sales" sheet />}>
        <table className={`${TABLE} fit-phone sm:min-w-[820px]`}>
          <thead><tr className={HEAD}>
            {th("Sale")}{th("Date", "max-sm:hidden")}{th("Customer", "max-sm:hidden")}{th("Items", "max-sm:hidden")}{th("Sold by", "max-sm:hidden")}{th("Paid by", "max-sm:hidden")}{th("Status", "max-sm:hidden")}{th("Total", "text-right")}
          </tr></thead>
          <tbody className={BODY}>
            {list.err ? <RowsFailed cols={COLS} what="sales" onRetry={list.reload} /> : !list.rows && <SkeletonRows cols={COLS} />}
            {!list.err && list.rows?.length === 0 && (filtered
              ? <TableEmpty cols={COLS} icon={<M n="search_off" c="text-lg" />} title="No sales match" body="Try other words, or clear the filters." action={<ControlButton onClick={() => { setQ(""); setCustom(false); put({ q: "", status: "", from: "", to: "", seller: "" }); }}>Clear filters</ControlButton>} />
              : <TableEmpty cols={COLS} icon={<M n="receipt_long" c="text-lg" />} title="No sales yet" body="Sales made at the counter show here." />)}
            {!list.err && list.rows?.map((s) => {
              const st = saleState(s);
              return (
                <tr key={s.id} className="cursor-pointer hover:bg-slate-50" {...clickableRow(() => put({ sale: s.id }))}>
                  <td className="whitespace-nowrap font-medium tabular-nums text-primary">{s.sale_number}<span className="block max-w-[230px] truncate text-xs font-normal text-ink-tertiary sm:hidden">{[fmtAt(s.created_at, tz), s.client_name || s.items].filter(Boolean).join(", ")}</span></td>
                  <td className="whitespace-nowrap tabular-nums max-sm:hidden">{day(s.created_at)} <span className="ml-1 text-ink-tertiary">{fmtAt(s.created_at, tz, CLOCK)}</span></td>
                  <td className="max-w-[160px] truncate max-sm:hidden">{s.client_name || <span className="text-ink-tertiary">Walk-in</span>}</td>
                  <td className="max-w-[240px] truncate max-sm:hidden" title={s.items}>{s.items}</td>
                  <td className="max-w-[130px] truncate max-sm:hidden">{s.seller_name}</td>
                  <td className="max-w-[170px] truncate max-sm:hidden" title={paidBy(s.kinds) || undefined}>{paidBy(s.kinds) || <span className="text-ink-tertiary">–</span>}</td>
                  <td className="max-sm:hidden"><Badge tone={st.tone} size="sm">{st.label}</Badge></td>
                  <td className={`whitespace-nowrap text-right font-medium tabular-nums ${s.voided_at ? "text-ink-tertiary line-through" : "text-ink-primary"}`}>{cash(s.total)}
                    <span className="mt-0.5 block font-normal no-underline sm:hidden"><Badge tone={st.tone} size="sm">{st.label}</Badge></span>
                    {!s.voided_at && (s.refunded || 0) > 0 && <span className="block text-xs font-normal text-ink-tertiary max-sm:hidden">−{cash(s.refunded)}</span>}</td>
                </tr>);
            })}
          </tbody>
        </table>
      </TableSheet>
      {readerOk && <Panel title="Card reader payments"><div className="p-2"><CardPaymentsList sales reloadKey={tick} /></div></Panel>}
      {open && <SaleDrawer id={open} onClose={() => put({ sale: "" })} onFlash={onFlash} onChanged={() => { list.reload(); setTick((n) => n + 1); }} />}
    </div>
  );
}
