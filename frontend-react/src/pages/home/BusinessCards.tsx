import { useEffect, useState } from "react";
import { wholeMoney as money } from "./words";
import Donut, { SLICE_DOT, type Slice } from "./charts/Donut";
import LineChart from "./charts/LineChart";
import { BlockFailed, Card, NumLink, OpenLink, Sk, usePhone } from "./parts";
import { links } from "./links";
import { chartModel, dayLabel } from "./SalesChart";
import { leftOut, periodWords, plural, salesTypeLabel, shopCostsLeftOut, shortMoney } from "./words";
import { shopToday, useShopTz } from "../../lib/shopTime";
import { failed, type Block, type Business } from "./types";

type B = Business;
const Shell = ({ title, sub, children, link, label }: { title: string; sub?: string; children: React.ReactNode; link?: React.ReactNode; label: string }) => (
  <Card label={label} className="flex h-full min-h-[300px] flex-col px-[22px] pb-3.5 pt-[18px] [@media(max-height:800px)]:min-h-[250px]">
    <h3 className="text-lg font-semibold leading-6 text-ink-primary">{title}</h3>
    {sub && <p className="text-label text-ink-tertiary">{sub}</p>}
    <div className="flex flex-1 flex-col justify-center py-2">{children}</div>
    <div className="flex min-h-5 flex-wrap items-baseline gap-x-4">{link}</div>
  </Card>
);
export const CardSkeleton = ({ label }: { label: string }) => <Card label={label} className="min-h-[300px] px-[22px] pt-[18px]"><span className="sr-only">Loading {label}</span><Sk className="h-5 w-64 max-w-full" /><Sk className="mt-2 h-3.5 w-80 max-w-full" /><Sk className="mt-5 h-40 w-full" /></Card>;
const Failed = ({ label, onRetry }: { label: string; onRetry: () => void }) => <Card label={label} className="flex min-h-[300px] items-center justify-center"><BlockFailed what={label} onRetry={onRetry} /></Card>;
/** ", up 27%". A percentage of a tiny or negative earlier figure says nothing ("up 570%"), so then the earlier figure itself is said. */
const upDown = (now: number | null, before: number | null) => {
  if (now == null || before == null) return "";
  if (Math.round(now) === Math.round(before)) return ", the same as before";
  const pct = before > 0 ? Math.abs(Math.round((now - before) / before * 100)) : null;
  return pct != null && pct <= 200 ? `, ${now > before ? "up" : "down"} ${pct}%` : `, ${now > before ? "up" : "down"} from ${money(Math.round(before))}`;
};
/** A short window (a 720px laptop): the cards draw lower so all four stay on one screen. */
function useShort() {
  const [short, setShort] = useState(() => typeof window !== "undefined" && window.innerHeight < 800);
  useEffect(() => { const on = () => setShort(window.innerHeight < 800); window.addEventListener("resize", on); return () => window.removeEventListener("resize", on); }, []);
  return short;
}
const legend = "grid min-w-0 flex-1 gap-y-3 text-sm";

export function ProfitCard({ b, onRetry }: { b: B; onRetry: () => void }) {
  const short = useShort(), tz = useShopTz(), today = tz ? shopToday(tz) : null;
  const p = b.profit as Block<NonNullable<Exclude<B["profit"], { error: true }>>>;
  if (failed(p)) return <Failed label="Profit" onRetry={onRetry} />;
  const w = periodWords(b.period), m = chartModel({ ...b, points: p.points, previous_points: p.previous_points, forecast: null, target: null }, "running");
  return (
    <Shell label="Profit" title={p.value == null ? "No profit to show yet" : `Profit is ${money(Math.round(p.value))}${upDown(p.value, p.previous)}`}
      sub={[`What is left after parts, wages and running costs, against ${w.beforeSoFar}.`, leftOut(p.unconverted), shopCostsLeftOut(p.shop_costs_left_out)].filter(Boolean).join(" ")} link={<OpenLink to={p.to || links.profitLoss(b)}>Open Profit &amp; loss</OpenLink>}>
      {m.now.length > 1 ? <LineChart height={short ? 140 : 190} length={m.length} xTicks={m.ticks} xLabel={m.label} todayLabel={m.endLabel(today)}
        format={(n) => money(Math.round(n))} short={shortMoney} name="Profit, running total" pastLabel={b.period === "month" ? "Last month" : "Before"}
        lines={[{ id: "now", label: w.now, values: m.now, tone: "now" }, ...(m.before.length ? [{ id: "before", label: w.before, values: m.before, tone: "past" as const }] : [])]}
        summary={p.value == null ? "No profit yet." : `Profit ${w.now} is ${money(Math.round(p.value))}${p.previous != null ? `, against ${money(Math.round(p.previous))} ${w.beforeSoFar}` : ""}.`} />
        : <p className="text-center text-sm text-ink-tertiary">Not enough days yet to draw a line.</p>}
    </Shell>
  );
}

const TYPE_TONE: Slice["tone"][] = ["main", "mid", "light", "past"];
type TypeRow = { key: string; label?: string };
const typeLabel = (r: TypeRow) => (r.key === "other" ? r.label || "Other" : salesTypeLabel(r.key));
const share = (n: number | null | undefined) => (n == null ? "–" : `${Math.round(n)}%`);
export function TypesCard({ b, onRetry }: { b: B; onRetry: () => void }) {
  const short = useShort(), phone = usePhone();
  const t = b.sales_types!;
  if (failed(t)) return <Failed label="Sales by type" onRetry={onRetry} />;
  // "Other" (what the three types don't cover) stays last whatever its size, so the rows add up to the total.
  const rows = [...t.rows].sort((x, y) => Number(x.key === "other") - Number(y.key === "other") || y.amount - x.amount), top = rows[0]?.key === "other" ? undefined : rows[0];
  return (
    <Shell label="Sales by type" title={top && t.total > 0 ? `Most money comes from ${typeLabel(top).toLowerCase()}` : "No sales yet in this period"}
      sub={`Share of sales ${periodWords(b.period).now}${rows.some((r) => r.margin_pct != null) ? ", and how much of it is profit" : ""}.`} link={<OpenLink to={`${links.report("total_profit", b)}#sales-by-type`}>Open sales and margins</OpenLink>}>
      <div className="flex items-center gap-6 max-sm:flex-col max-sm:items-stretch">
        <span className="shrink-0 max-sm:mx-auto"><Donut size={phone ? 128 : short ? 140 : 168} slices={rows.map((r, i) => ({ id: r.key, value: Math.max(0, r.amount), tone: r.key === "other" ? "past" : TYPE_TONE[i] || "past" }))} big={top && t.total > 0 ? share(top.share_pct) : "–"} small={top && t.total > 0 ? typeLabel(top).toLowerCase() : "no sales"} /></span>
        <ul className={legend}>
          {rows.map((r, i) => (
            <li key={r.key} className="flex items-baseline gap-2.5">
              <span aria-hidden className={`h-2.5 w-2.5 shrink-0 self-center rounded-sm ${SLICE_DOT[r.key === "other" ? "past" : TYPE_TONE[i] || "past"]}`} /><NumLink to={r.to} className="min-w-0 flex-1 truncate text-ink-primary">{typeLabel(r)}</NumLink>
              <span className="font-medium tabular-nums text-ink-primary" title={money(r.amount)}>{share(r.share_pct)}</span>
              {r.margin_pct != null && <span className="w-24 text-right text-label tabular-nums text-ink-tertiary">{Math.round(r.margin_pct)}% is profit</span>}
            </li>
          ))}
        </ul>
      </div>
    </Shell>
  );
}

const BUCKET: Record<string, { label: string; tone: string }> = {
  not_due: { label: "Not due yet", tone: "bg-slate-300" }, "1_7": { label: "1 to 7 days", tone: "bg-amber-500" }, "8_14": { label: "8 to 14 days", tone: "bg-amber-500" },
  "15_30": { label: "15 to 30 days", tone: "bg-rose-600" }, "30_plus": { label: "Over 30 days", tone: "bg-rose-600" },
};
export function OwedCard({ b, onRetry }: { b: B; onRetry: () => void }) {
  const o = b.owed!;
  if (failed(o)) return <Failed label="Money owed" onRetry={onRetry} />;
  // Work with prices but no invoice yet (mostly open jobs) is part of "To collect" but it isn't late money:
  // it is one quiet line beside the link, and the bars are invoices only.
  const ni = o.not_invoiced && o.not_invoiced.amount > 0 ? o.not_invoiced : null;
  const shown: { key: string; amount: number; invoices: number; jobs?: number }[] = o.buckets.filter((k) => k.key !== "30_plus" || k.amount > 0), max = Math.max(1, ...shown.map((k) => k.amount));
  const young = o.buckets.filter((k) => k.key === "1_7" || k.key === "8_14").reduce((s, k) => s + k.amount, 0);
  return (
    <Shell label="Money owed" title={o.overdue > 0 ? `${money(Math.round(o.overdue))} is overdue` : o.total > 0 ? "Nothing is overdue" : "Nobody owes you money"}
      sub={o.overdue > 0 ? `${young * 2 >= o.overdue ? "Most of it is less than two weeks late." : "Most of it is more than two weeks late."} Bars show days past the due date.` : o.total > 0 ? `${money(Math.round(o.total))} is still to come in, none of it late.` : undefined}
      link={<><OpenLink to={links.invoices(o.overdue > 0 ? "overdue" : "unpaid")}>{o.overdue > 0 ? "Open overdue invoices" : "Open unpaid invoices"}</OpenLink>
        {ni && <span className="text-label text-ink-tertiary max-sm:w-full sm:ml-auto" title="Jobs that already have prices and no invoice yet. It is part of To collect, and it isn't late.">Not invoiced yet, {plural(ni.jobs, "job")}: <span className="tabular-nums text-ink-secondary">{money(Math.round(ni.amount))}</span></span>}</>}>
      {o.total > 0 && (
        <ul className="flex h-[190px] items-end gap-4 border-b [@media(max-height:800px)]:h-[140px] border-slate-300 px-4 sm:gap-7 sm:px-10" aria-label="Money owed by how late it is">
          {shown.map((k) => (
            <li key={k.key} className="flex h-full min-w-0 flex-1 flex-col items-center justify-end" aria-label={`${BUCKET[k.key]?.label}: ${money(k.amount)}, ${plural(k.invoices, "invoice")}`}>
              <span className="whitespace-nowrap text-sm font-medium tabular-nums text-ink-primary">{k.amount > 0 && shown.length > 4 ? shortMoney(k.amount) : money(k.amount)}</span>
              <span aria-hidden className={`w-full max-w-[72px] rounded-t ${BUCKET[k.key]?.tone || "bg-slate-300"}`} style={{ height: `${k.amount > 0 ? Math.max(3, k.amount / max * 78) : 0}%` }} />
            </li>
          ))}
        </ul>
      )}
      {o.total > 0 && <ul aria-hidden className="flex gap-4 px-4 pt-1.5 text-xs text-ink-tertiary sm:gap-7 sm:px-10">{shown.map((k) => <li key={k.key} className="min-w-0 flex-1 text-center">{BUCKET[k.key]?.label}</li>)}</ul>}
    </Shell>
  );
}

/** "7 of 10 estimates get approved". Near the ends the rounding would lie ("10 of 10" with one
 *  declined, "0 of 10" with one approved), so there the percentage itself is said. */
export function approvedWords(pct: number): string {
  const n = Math.round(pct / 10), whole = Math.round(pct);
  return (n === 10 && pct < 100) || (n === 0 && pct > 0) ? `${whole === 100 ? 99 : whole === 0 ? 1 : whole}% of estimates get approved` : `${n} of 10 estimates get approved`;
}
export function EstimatesCard({ b, onRetry }: { b: B; onRetry: () => void }) {
  const short = useShort(), phone = usePhone();
  const e = b.estimates!;
  if (failed(e)) return <Failed label="Estimates" onRetry={onRetry} />;
  const total = e.approved + e.waiting + e.declined, w = periodWords(b.period), pctNow = e.approved_pct;
  const rows: [string, number, Slice["tone"]][] = [["Approved", e.approved, "main"], ["Waiting for an answer", e.waiting, "warn"], ["Declined", e.declined, "past"]];
  return (
    <Shell label="Estimates" title={pctNow == null || total === 0 ? "No estimates sent yet" : approvedWords(pctNow)}
      sub={pctNow == null || e.previous_pct == null ? undefined : Math.round(pctNow) === Math.round(e.previous_pct) ? `The same as ${w.before}.` : pctNow > e.previous_pct ? `Better than ${w.before}.` : `Lower than ${w.before}, when it was ${Math.round(e.previous_pct)}%.`}
      link={<OpenLink to={links.quick("quotes")}>Open waiting estimates</OpenLink>}>
      <div className="flex items-center gap-6 max-sm:flex-col max-sm:items-stretch">
        <span className="shrink-0 max-sm:mx-auto"><Donut size={phone ? 128 : short ? 140 : 168} slices={rows.map(([l, v, tone]) => ({ id: l, value: v, tone }))} big={pctNow == null ? "–" : `${Math.round(pctNow)}%`} small="approved" /></span>
        <ul className={legend}>{rows.map(([l, v, tone]) => <li key={l} className="flex items-baseline gap-2.5"><span aria-hidden className={`h-2.5 w-2.5 shrink-0 self-center rounded-sm ${SLICE_DOT[tone]}`} /><span className="min-w-0 flex-1 truncate text-ink-primary">{l}</span><span className="font-medium tabular-nums text-ink-primary">{v}</span></li>)}</ul>
      </div>
    </Shell>
  );
}

export function TopServicesCard({ b, onRetry }: { b: B; onRetry: () => void }) {
  const t = b.top_services!;
  if (failed(t)) return <Failed label="Top services" onRetry={onRetry} />;
  const rows = t.slice(0, 6), max = Math.max(1, ...rows.map((r) => r.amount));
  return (
    <Shell label="Top services" title={rows[0] ? `${rows[0].name} brings in the most` : "No services sold yet"} sub={`Sales by service ${periodWords(b.period).now}.`} link={<OpenLink to={links.report("provided_services", b, "earned")}>Open Services provided</OpenLink>}>
      <ul className="grid gap-y-3 text-sm">{rows.map((r) => <li key={r.name} className="grid grid-cols-[minmax(0,10rem)_1fr_auto] items-center gap-3"><span className="truncate text-ink-primary" title={r.name}>{r.name}</span><span aria-hidden className="h-3"><span className="block h-full rounded-r bg-primary" style={{ width: `${Math.max(2, r.amount / max * 100)}%` }} /></span><span className="font-medium tabular-nums text-ink-primary">{money(r.amount)}</span></li>)}</ul>
    </Shell>
  );
}

export function JobsCard({ b, onRetry }: { b: B; onRetry: () => void }) {
  const j = b.jobs!;
  if (failed(j)) return <Failed label="Jobs in and finished" onRetry={onRetry} />;
  // This card always covers the weeks the server sends (the last 8), whatever period Home is on: it says so, and opens those dates.
  const span = `last ${plural(j.weeks.length || 8, "week")}`, weekEnd = (from: string) => { const [y, mo, d] = from.split("-").map(Number); return new Date(Date.UTC(y, mo - 1, d + 6)).toISOString().slice(0, 10); };
  const max = Math.max(1, ...j.weeks.flatMap((x) => [x.created, x.finished])), inN = j.weeks.reduce((s, x) => s + x.created, 0), out = j.weeks.reduce((s, x) => s + x.finished, 0);
  return (
    <Shell label="Jobs in and finished" title={inN + out === 0 ? `No jobs in the ${span} yet` : out >= inN ? "Jobs are finished as fast as they come in" : "More jobs come in than get finished"} sub={`${span[0].toUpperCase()}${span.slice(1)}: ${plural(inN, "job")} in, ${out} finished, by week.`}
      link={<OpenLink to={links.created(j.weeks.length ? { from: j.weeks[0].from, to: weekEnd(j.weeks[j.weeks.length - 1].from) } : b)}>Open the jobs that came in</OpenLink>}>
      <ul className="flex h-[170px] items-end gap-4 border-b border-slate-300 px-2" aria-label="Jobs in and finished by week">
        {j.weeks.map((x) => (
          <li key={x.from} className="flex h-full flex-1 items-end justify-center gap-1" aria-label={`Week of ${dayLabel(x.from, 0)}: ${x.created} in, ${x.finished} finished`}>
            {[[x.created, "bg-white ring-1 ring-inset ring-primary"], [x.finished, "bg-primary"]].map(([v, c], i) => <span key={i} className="flex h-full w-[30%] max-w-[30px] flex-col items-center justify-end"><span className="text-xs tabular-nums text-ink-secondary">{v}</span><span aria-hidden className={`w-full rounded-t ${c}`} style={{ height: `${(v as number) / max * 80}%` }} /></span>)}
          </li>
        ))}
      </ul>
      <ul aria-hidden className="flex gap-4 px-2 pt-1.5 text-xs text-ink-tertiary">{j.weeks.map((x) => <li key={x.from} className="flex-1 text-center">{dayLabel(x.from, 0)}</li>)}</ul>
    </Shell>
  );
}
