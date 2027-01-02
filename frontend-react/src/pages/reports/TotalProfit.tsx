import { useEffect, useRef, useState } from "react";
import TeklySelect from "../../components/TeklySelect";
import { buttonClass } from "../../components/Button";
import { useNavigate } from "react-router-dom";
import { api, openAuthedDoc } from "../../api/client";
import { alertDialog } from "../../lib/dialog";
import { useMe } from "../../context/Me";
import DateField from "../../components/DateField";
import { M } from "../../components/Shell";
import { money } from "../orders/types";
import { clickableRow } from "../../lib/clickable";
import { KIND_LABEL, drillRows, trend, type Drill, type ProfitRow } from "./profitView";
import { laborText, laborWord } from "../../lib/labor";
import { Badge } from "../../components/Card";
import { theadRowClass } from "../../components/Table";

type Bucket = { count: number; revenue: number; tax: number; cogs?: number; labour_cost: number; commission: number; profit?: number; written_off: number };
type Group = Bucket & { name: string; jobs: number; dropped: number; sales: number; location_id?: string | null; employee_id?: string | null };
type Report = {
  totals: Bucket & { margin_pct?: number };
  // other = refunds, returns and credit notes in the period not inside a job above, and invoices
  // that bill no job; it counts toward the totals so the buckets add up to them.
  buckets: { jobs: Bucket; dropped: Bucket; sales: Bucket; other?: Bucket };
  previous: Bucket & { buckets: { jobs: Bucket; dropped: Bucket; sales: Bucket; other?: Bucket }; range?: { from: string; to: string } };
  by_location: Group[]; by_technician: Group[]; rows: ProfitRow[];
  labels?: { jobs?: string };
};

const iso = (d: Date) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
const n = (v: number | undefined) => (typeof v === "number" ? v : null);

function TrendChip({ cur, prev }: { cur: number | null; prev: number | null }) {
  if (cur == null || prev == null) return null;
  const t = trend(cur, prev);
  const tone = t.dir === "up" ? "success" : t.dir === "down" ? "danger" : "neutral";
  return (
    <span className="inline-flex" title={`Last period: ${money(prev)}`}><Badge tone={tone} size="sm" className="gap-0.5">
      <M n={t.dir === "up" ? "trending_up" : t.dir === "down" ? "trending_down" : "trending_flat"} c="text-xs" />{t.label}
    </Badge></span>
  );
}

export default function TotalProfit({ locs, start }: { locs: { id: string; name: string }[]; /** Dates and branch a link opened this with. */ start?: { from?: string; to?: string; location?: string } }) {
  const nav = useNavigate();
  const { can } = useMe();
  const [from, setFrom] = useState(start?.from || iso(new Date(Date.now() - 29 * 864e5)));
  const [to, setTo] = useState(start?.to || iso(new Date()));
  const [locId, setLocId] = useState(start?.location || "");
  const [techId, setTechId] = useState("");
  const [techs, setTechs] = useState<{ id: string; name: string }[]>([]);
  const [rep, setRep] = useState<Report | null>(null);
  const jumped = useRef(false);   // a link to "#sales-by-type" scrolls to the cards once
  const [err, setErr] = useState("");
  const [drill, setDrill] = useState<{ title: string; d: Drill } | null>(null);

  useEffect(() => { api.get<any>("/staff/employees").then((r) => setTechs(r.items || r || [])).catch(() => setTechs([])); }, []);
  // The page and its CSV use the same filters.
  function query(f = from, t = to) {
    const qs = new URLSearchParams({ date_from: f, date_to: t });
    if (locId) qs.set("location_id", locId);
    if (techId) qs.set("technician_id", techId);
    return qs.toString();
  }
  function load(f = from, t = to) {
    setRep(null); setErr("");
    api.get<Report>(`/reports/total-profit?${query(f, t)}`).then(setRep).catch((e) => setErr(e?.message || "Couldn't load the report."));
  }
  function exportCsv() {
    openAuthedDoc(`/reports/total-profit.csv?${query()}`).catch((e) => alertDialog(e?.message || "Couldn't export the report."));
  }
  useEffect(() => { load(); }, [locId, techId]);   // eslint-disable-line react-hooks/exhaustive-deps

  const costsHidden = !!rep && rep.totals.profit === undefined;
  type CardKey = "jobs" | "dropped" | "sales" | "other";
  const other = rep?.buckets.other;
  const showOther = !!other && (other.revenue !== 0 || (other.profit ?? 0) !== 0 || other.tax !== 0);
  const cards: { key: CardKey; title: string; hint: string; icon: string }[] = [
    // The server names this count: jobs closed OR billed in the period, so it isn't "finished jobs".
    { key: "jobs", title: rep?.labels?.jobs || "Jobs", hint: "Jobs closed, or invoiced and sent", icon: "build" },
    { key: "dropped", title: "Dropped work orders", hint: "Money paid and kept on work orders that weren't finished", icon: "block" },
    { key: "sales", title: "Counter sales", hint: "Sales without a job", icon: "point_of_sale" },
    ...(showOther ? [{ key: "other" as const, title: "Refunds and other", hint: "Refunds and returns made this period for jobs from other periods, plus invoices not tied to a job", icon: "undo" }] : []),
  ];
  const kindOf = { jobs: "job", dropped: "dropped", sales: "sale", other: "other" } as const;
  const day = (v: string) => new Date(v).toLocaleDateString();
  const shown = rep && drill ? drillRows(rep.rows, drill.d) : [];

  return (
    <div className="space-y-4">
      <div className="bg-white rounded-2xl border border-slate-200/90 shadow-clay-sm p-3.5 flex items-center gap-2 flex-wrap text-xs">
        <h3 className="text-sm font-semibold text-ink-primary mr-auto">Total profit</h3>
        {locs.length > 1 && (
          <TeklySelect aria-label="Location" value={locId} onChange={(e) => setLocId(e.target.value)} className="glass-input h-9 px-2.5 rounded-xl">
            <option value="">All locations</option>
            {locs.map((l) => <option key={l.id} value={l.id}>{l.name}</option>)}
          </TeklySelect>
        )}
        <TeklySelect aria-label="Technician" value={techId} onChange={(e) => setTechId(e.target.value)} className="glass-input h-9 px-2.5 rounded-xl">
          <option value="">Everyone</option>
          {techs.map((t) => <option key={t.id} value={t.id}>{t.name}</option>)}
        </TeklySelect>
        <DateField mode="date" value={from} onChange={setFrom} className="w-36" />
        <span className="text-ink-tertiary">→</span>
        <DateField mode="date" value={to} onChange={setTo} className="w-36" />
        <button onClick={() => load()} className={buttonClass("primary", "md")}>Show</button>
        {/* the CSV route also checks this permission */}
        {can("can_export_sales") && (
          <button type="button" onClick={exportCsv}
            className={buttonClass("secondary", "md")}><M n="download" c="text-sm" />Export</button>
        )}
      </div>

      {err && <div role="alert" className="text-xs text-rose-600">{err}</div>}
      {!rep && !err && <div className="text-xs text-ink-tertiary">Adding it up…</div>}

      {rep && (
        <>
          <div className="bg-white rounded-2xl border border-slate-200/90 shadow-clay-card p-4 flex flex-wrap items-end gap-x-8 gap-y-3">
            {/* A role that can't see costs gets no profit figures at all (like Orderry), just sales. */}
            {!costsHidden && <div>
              <p className="text-xs font-semibold text-ink-tertiary">Profit for the period</p>
              <p data-testid="profit-total" className={`text-3xl font-bold tabular-nums ${(n(rep.totals.profit) ?? 0) < 0 ? "text-rose-600" : "text-ink-primary"}`}>
                {money(rep.totals.profit)}
              </p>
              <p className="text-xs text-ink-tertiary">Before running costs like rent and wages</p>
              <div className="mt-1 flex items-center gap-1.5 flex-wrap">
                <TrendChip cur={n(rep.totals.profit)} prev={n(rep.previous.profit)} />
                {rep.previous.range && <span className="text-xs text-ink-tertiary">vs {day(rep.previous.range.from)} – {day(rep.previous.range.to)}</span>}
              </div>
            </div>}
            <div className="text-xs text-ink-secondary space-y-0.5">
              <p>Sales <span className="font-semibold text-ink-primary tabular-nums">{money(rep.totals.revenue)}</span></p>
              <p>Tax collected <span className="font-semibold text-ink-primary tabular-nums">{money(rep.totals.tax)}</span></p>
              <p>Commissions <span className="font-semibold text-ink-primary tabular-nums">{money(rep.totals.commission)}</span></p>
              {rep.totals.written_off > 0 && <p>Not charged on dropped jobs (written off, not in sales) <span className="font-semibold text-ink-primary tabular-nums">{money(rep.totals.written_off)}</span></p>}
            </div>
          </div>

          <div id="sales-by-type" ref={(el) => { if (el && window.location.hash === "#sales-by-type" && !jumped.current) { jumped.current = true; el.scrollIntoView?.({ block: "start" }); } }} className={`grid scroll-mt-4 grid-cols-1 gap-3 ${cards.length > 3 ? "sm:grid-cols-2 xl:grid-cols-4" : "sm:grid-cols-3"}`}>
            {cards.map((c) => {
              const b = rep.buckets[c.key]!;
              const pb = rep.previous.buckets[c.key];
              return (
                <button key={c.key} data-testid={`profit-card-${c.key}`} type="button" onClick={() => setDrill({ title: c.title, d: { kind: kindOf[c.key] } })}
                  className="text-left bg-white rounded-2xl border border-slate-200/90 shadow-clay-sm p-3.5 hover:border-primary/40 hover:shadow-clay-card transition-colors">
                  <div className="flex items-center gap-2">
                    <M n={c.icon} c="text-base text-primary" />
                    <span className="text-xs font-semibold text-ink-primary">{c.title}</span>
                    {c.key !== "other" && <span className="ml-auto text-xs text-ink-tertiary">{b.count}</span>}
                  </div>
                  <p data-testid="card-amount" className={`mt-2 text-xl font-semibold tabular-nums ${(costsHidden ? b.revenue : b.profit ?? 0) < 0 ? "text-rose-600" : "text-ink-primary"}`}>{costsHidden ? money(b.revenue) : money(b.profit)}</p>
                  <p className="text-xs text-ink-tertiary">{costsHidden ? "Sales" : `Profit on ${money(b.revenue)} of sales`}</p>
                  {!costsHidden && pb && <div className="mt-1.5"><TrendChip cur={n(b.profit)} prev={n(pb.profit)} /></div>}
                  <p className="mt-1.5 text-xs text-ink-tertiary">{c.hint}</p>
                </button>
              );
            })}
          </div>

          <div className="grid grid-cols-1 lg:grid-cols-2 gap-3">
            {([["By location", rep.by_location, "location_id"], ["By technician", rep.by_technician, "employee_id"]] as const).map(([title, list, key]) => (
              <div key={title} className="bg-white rounded-2xl border border-slate-200/90 shadow-clay-sm overflow-hidden">
                <div className="p-3 border-b border-slate-100 text-xs font-semibold text-ink-primary">{title}</div>
                <table className="w-full text-left text-xs">
                  <thead><tr className={theadRowClass}>
                    <th className="py-2 px-3">Name</th><th className="py-2 px-3 text-right">Jobs (incl. dropped) · Sales</th>
                    <th className="py-2 px-3 text-right">Sales</th>{!costsHidden && <th className="py-2 px-3 text-right">Profit</th>}
                  </tr></thead>
                  <tbody className="divide-y divide-slate-100">
                    {list.length === 0 && <tr><td colSpan={costsHidden ? 3 : 4} className="py-4 px-3 text-ink-tertiary">Nothing in this period.</td></tr>}
                    {list.map((g, i) => (
                      <tr key={i} {...clickableRow(() => setDrill({ title: `${key === "location_id" ? "Location" : "Technician"}: ${key === "employee_id" && !g.employee_id ? "Nobody assigned" : g.name}`, d: { [key]: (g as any)[key] ?? "" } }))}
                        className="cursor-pointer hover:bg-blue-50/50">
                        <td className="py-2 px-3 font-semibold text-ink-primary">{key === "employee_id" && !g.employee_id ? "Nobody assigned" : g.name}</td>
                        <td className="py-2 px-3 text-right tabular-nums">{g.jobs + g.dropped} · {g.sales}</td>
                        <td className="py-2 px-3 text-right tabular-nums">{money(g.revenue)}</td>
                        {!costsHidden && <td className={`py-2 px-3 text-right tabular-nums font-semibold ${(g.profit ?? 0) < 0 ? "text-rose-600" : "text-ink-primary"}`}>{money(g.profit)}</td>}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ))}
          </div>

          {drill && (
            <div className="bg-white rounded-2xl border border-slate-200/90 shadow-clay-card overflow-hidden">
              <div className="p-3 border-b border-slate-100 flex items-center gap-2">
                <span className="text-xs font-semibold text-ink-primary">{drill.title}</span>
                <span className="text-xs text-ink-tertiary">{shown.length} {shown.length === 1 ? "entry" : "entries"}</span>
                <button type="button" onClick={() => setDrill(null)} className="ml-auto text-xs font-semibold text-ink-secondary hover:text-primary">Close</button>
              </div>
              <div className="overflow-auto max-h-[50vh]">
                <table className="w-full text-left text-xs">
                  <thead className="sticky top-0 bg-white"><tr className={theadRowClass}>
                    <th className="py-2 px-3">Number</th><th className="py-2 px-3">What</th><th className="py-2 px-3">Date</th>
                    <th className="py-2 px-3">Customer</th><th className="py-2 px-3 text-right">Sales</th><th className="py-2 px-3 text-right">Tax</th>
                    {!costsHidden && <th className="py-2 px-3 text-right">Parts</th>}
                    <th className="py-2 px-3 text-right">{laborText("Labour")}</th><th className="py-2 px-3 text-right">Commission</th>
                    {!costsHidden && <th className="py-2 px-3 text-right">Profit</th>}
                  </tr></thead>
                  <tbody className="divide-y divide-slate-100">
                    {shown.length === 0 && <tr><td colSpan={10} className="py-4 px-3 text-ink-tertiary">Nothing here for this period.</td></tr>}
                    {shown.map((r) => (
                      <tr key={r.kind + (r.id ?? "")} className="hover:bg-blue-50/50">
                        <td className="py-2 px-3 whitespace-nowrap">
                          {r.kind === "other" ? <span className="text-ink-tertiary">—</span>
                            : r.kind === "sale"
                            ? <span className="font-mono font-semibold">{r.number}</span>
                            : <button type="button" onClick={() => nav(`/orders?open=${r.id}`)} className="font-mono font-semibold text-primary hover:underline">{r.number}</button>}
                        </td>
                        <td className="py-2 px-3">{KIND_LABEL[r.kind]}{r.reason ? <span className="text-ink-tertiary"> · {r.reason}</span> : null}
                          {r.written_off > 0 && <span className="block text-xs text-ink-tertiary">{money(r.written_off)} written off</span>}</td>
                        <td className="py-2 px-3 whitespace-nowrap">{day(r.date)}</td>
                        <td className="py-2 px-3">{r.client_name || "—"}</td>
                        <td className="py-2 px-3 text-right tabular-nums">{money(r.revenue)}</td>
                        <td className="py-2 px-3 text-right tabular-nums">{money(r.tax)}</td>
                        {!costsHidden && <td className="py-2 px-3 text-right tabular-nums">{money(r.cogs)}</td>}
                        <td className="py-2 px-3 text-right tabular-nums">{money(r.labour_cost)}</td>
                        <td className="py-2 px-3 text-right tabular-nums">{money(r.commission)}</td>
                        {!costsHidden && <td className={`py-2 px-3 text-right tabular-nums whitespace-nowrap font-semibold ${(r.profit ?? 0) < 0 ? "text-rose-600" : "text-ink-primary"}`}>{money(r.profit)}</td>}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}
          <p className="text-xs text-ink-tertiary">
            Profit = sales − parts − {laborWord(true)} − commissions. Jobs count on the day they were closed, invoiced and sent, or dropped; a dropped job counts only the money you kept. Sales matches Sales on Reports and the P&L. Paid on Home is money in on the day it arrived, so it can differ. With a technician picked, refunds that aren't on a job are left out.
          </p>
        </>
      )}
    </div>
  );
}
