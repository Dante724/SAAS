// P3-08 — Marketing: jobs, revenue and profit per source and campaign, what the shop spent and the
// cost per job. The figures are Job profitability's (one profit engine, services/profit). Profit
// shows only for people with "See profit"; everyone else sees the column greyed with the reason.
import { useEffect, useState } from "react";
import TeklySelect from "../../components/TeklySelect";
import DateField from "../../components/DateField";
import DirectorySelect from "../../components/DirectorySelect";
import { buttonClass } from "../../components/Button";
import { theadRowClass } from "../../components/Table";
import { M } from "../../components/Shell";
import { api } from "../../api/client";
import { money } from "../orders/types";
import { useMe } from "../../context/Me";
import { shopTodayDate } from "../../lib/shopTime";

export type Cell = { source: string; campaign: string | null; jobs: number; revenue: number; profit?: number | null; spend: number; cost_per_job: number | null };
export type SourceRow = Cell & { campaigns: Cell[] };
export type MarketingData = { sources: SourceRow[]; totals: Omit<Cell, "source" | "campaign">; profit_locked: string | null };
type Spend = { id: string; month: string; source: string; campaign: string | null; amount: number; note?: string | null };

const iso = (d: Date) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
// The shop's day, not the browser's: the report must include today's jobs wherever it is opened.
const firstOfMonth = () => { const d = shopTodayDate(); return iso(new Date(d.getFullYear(), d.getMonth(), 1)); };
const inp = "glass-input rounded-lg px-2.5 py-1.5 text-xs";
const num = "py-2.5 px-4 text-right tabular-nums";

export function profitCell(c: { profit?: number | null }, locked: string | null) {
  if (locked || c.profit == null) return <span className="text-ink-tertiary" title={locked || undefined}>—</span>;
  return <span className={c.profit < 0 ? "text-rose-600" : "text-ink-primary"}>{money(c.profit)}</span>;
}

export const SPEND_LOCKED = "Needs the Record expenses right";

export default function MarketingReport({ locs }: { locs: { id: string; name: string }[] }) {
  const { can } = useMe();
  const mayAddSpend = can("can_create_expenses");
  const [from, setFrom] = useState(firstOfMonth());
  const [to, setTo] = useState(() => iso(shopTodayDate()));
  const [locId, setLocId] = useState("");
  const [rep, setRep] = useState<MarketingData | null>(null);
  const [err, setErr] = useState("");
  const [open, setOpen] = useState<Record<string, boolean>>({});
  const [spendOpen, setSpendOpen] = useState(false);

  function load() {
    const qs = new URLSearchParams({ date_from: from, date_to: to });
    if (locId) qs.set("location_id", locId);
    setErr("");
    api.get<MarketingData>(`/marketing/report?${qs}`).then(setRep).catch((e) => { setRep(null); setErr(e.message); });
  }
  useEffect(load, [from, to, locId]); // eslint-disable-line react-hooks/exhaustive-deps

  const locked = rep?.profit_locked || null;
  const row = (c: Cell, label: React.ReactNode, sub = false, key?: string) => (
    <tr key={key} className={sub ? "bg-slate-50/50" : "odd:bg-white"}>
      <td className={`py-2.5 px-4 ${sub ? "pl-10 text-ink-secondary" : "font-semibold text-ink-primary"}`}>{label}</td>
      <td className={num}>{c.jobs}</td>
      <td className={num}>{money(c.revenue)}</td>
      <td className={`${num} ${locked ? "bg-slate-50" : ""}`}>{profitCell(c, locked)}</td>
      <td className={num}>{c.spend ? money(c.spend) : <span className="text-ink-tertiary">—</span>}</td>
      <td className={num}>{c.cost_per_job != null ? money(c.cost_per_job) : <span className="text-ink-tertiary">—</span>}</td>
    </tr>
  );

  return (
    <div className="space-y-4">
      <div className="bg-white rounded-2xl border border-slate-200/90 shadow-clay-sm p-3.5 flex items-center gap-2 flex-wrap text-xs">
        <button type="button" onClick={() => setSpendOpen(true)} disabled={!mayAddSpend} title={mayAddSpend ? undefined : SPEND_LOCKED}
          className={buttonClass("primary", "sm")}><M n="add" c="text-sm" />Add spend</button>
        {!mayAddSpend && <span className="text-2xs text-ink-tertiary">{SPEND_LOCKED}</span>}
        <div className="ml-auto flex items-center gap-2 flex-wrap">
          {locs.length > 1 && (
            <TeklySelect aria-label="Location" value={locId} onChange={(e) => setLocId(e.target.value)} className={inp}>
              <option value="">All locations</option>
              {locs.map((l) => <option key={l.id} value={l.id}>{l.name}</option>)}
            </TeklySelect>
          )}
          <DateField mode="date" value={from} onChange={setFrom} className="w-36" />
          <span className="text-ink-tertiary">→</span>
          <DateField mode="date" value={to} onChange={setTo} className="w-36" />
        </div>
      </div>

      {err && <div role="alert" className="text-xs text-rose-600">{err}</div>}
      {!rep && !err && <div className="text-xs text-ink-tertiary">Adding it up…</div>}

      {rep && (
        <div className="bg-white rounded-2xl border border-slate-200/90 shadow-clay-card overflow-hidden">
          <div className="p-3.5 border-b border-slate-100 flex items-baseline justify-between gap-3">
            <h3 className="text-sm font-bold text-ink-primary">Where your paying customers came from</h3>
            <p className="text-2xs text-ink-tertiary">Jobs finished in the period, as in Job profitability</p>
          </div>
          <table className="w-full text-left border-collapse text-xs">
            <thead><tr className={theadRowClass}>
              <th className="py-3 px-4">Source</th><th className="py-3 px-4 text-right">Jobs</th><th className="py-3 px-4 text-right">Revenue</th>
              <th className={`py-3 px-4 text-right ${locked ? "text-ink-tertiary" : ""}`} title={locked || undefined}>
                Profit{locked && <span className="ml-1 font-normal">({locked})</span>}
              </th>
              <th className="py-3 px-4 text-right">Spend</th><th className="py-3 px-4 text-right">Cost per paying job</th>
            </tr></thead>
            <tbody className="divide-y divide-slate-100 font-medium text-ink-secondary">
              {rep.sources.length === 0 && <tr><td colSpan={6} className="py-8 px-4 text-center text-ink-tertiary">No paid jobs or spend in this period.</td></tr>}
              {rep.sources.flatMap((s) => {
                const hasCamps = s.campaigns.length > 0;
                const label = (
                  <span className="inline-flex items-center gap-1.5">
                    {hasCamps ? (
                      <button type="button" aria-expanded={!!open[s.source]} onClick={() => setOpen({ ...open, [s.source]: !open[s.source] })}
                        className="inline-flex items-center gap-1 hover:text-primary">
                        <M n={open[s.source] ? "expand_more" : "chevron_right"} c="text-sm" />{s.source}
                      </button>
                    ) : <span className="pl-5">{s.source}</span>}
                    {hasCamps && <span className="text-2xs font-normal text-ink-tertiary">{s.campaigns.length} campaign{s.campaigns.length > 1 ? "s" : ""}</span>}
                  </span>
                );
                return [row(s, label, false, s.source),
                  ...(open[s.source] ? s.campaigns.map((c) => row(c, c.campaign || "No campaign", true, `${s.source}/${c.campaign}`)) : [])];
              })}
            </tbody>
            {rep.sources.length > 0 && (
              <tfoot><tr className="border-t border-slate-200 font-bold text-ink-primary">
                <td className="py-2.5 px-4">Total</td><td className={num}>{rep.totals.jobs}</td><td className={num}>{money(rep.totals.revenue)}</td>
                <td className={`${num} ${locked ? "bg-slate-50" : ""}`}>{profitCell(rep.totals, locked)}</td>
                <td className={num}>{money(rep.totals.spend)}</td>
                <td className={num}>{rep.totals.cost_per_job != null ? money(rep.totals.cost_per_job) : "—"}</td>
              </tr></tfoot>
            )}
          </table>
        </div>
      )}
      {spendOpen && <SpendDrawer from={from} to={to} onClose={() => setSpendOpen(false)} onChanged={load} canDelete={mayAddSpend} />}
    </div>
  );
}

function SpendDrawer({ from, to, onClose, onChanged, canDelete }: { from: string; to: string; onClose: () => void; onChanged: () => void; canDelete: boolean }) {
  const [items, setItems] = useState<Spend[] | null>(null);
  const [f, setF] = useState({ month: from.slice(0, 7), source: "", campaign: "", amount: "" });
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const list = () => api.get<{ items: Spend[] }>(`/marketing/spend?date_from=${from}&date_to=${to}`).then((r) => setItems(r.items)).catch(() => setItems([]));
  useEffect(() => { list(); }, []); // eslint-disable-line react-hooks/exhaustive-deps

  async function save() {
    if (!f.source) return setErr("Pick a source");
    if (!(Number(f.amount) >= 0) || f.amount === "") return setErr("Enter what you spent");
    setBusy(true); setErr("");
    try {
      await api.post("/marketing/spend", { month: f.month, source: f.source, campaign: f.campaign || null, amount: Number(f.amount) });
      setF({ ...f, campaign: "", amount: "" });
      await list(); onChanged();
    } catch (e: any) { setErr(e.message); } finally { setBusy(false); }
  }
  async function remove(id: string) {
    await api.del(`/marketing/spend/${id}`).catch((e) => setErr(e.message));
    await list(); onChanged();
  }

  return (
    <div role="presentation" className="fixed inset-0 z-50 flex justify-end bg-slate-900/20" onClick={onClose}>
      <div role="dialog" aria-label="Marketing spend" className="h-full w-full max-w-md bg-white shadow-xl flex flex-col" onClick={(e) => e.stopPropagation()}>
        <div className="px-5 py-4 border-b border-slate-100 flex items-center justify-between">
          <h3 className="text-sm font-semibold text-ink-primary">Marketing spend</h3>
          <button aria-label="Close" onClick={onClose} className="w-7 h-7 rounded-lg hover:bg-slate-100 flex items-center justify-center text-ink-tertiary"><M n="close" c="text-base" /></button>
        </div>
        <div className="flex-1 overflow-y-auto p-5 space-y-4 text-xs">
          <p className="text-ink-tertiary">What you paid for ads and promotions each month. It gives the cost per paying job in the report.</p>
          <div className="grid grid-cols-2 gap-3">
            <label className="space-y-1"><span className="font-medium text-ink-secondary">Month</span>
              <input type="month" aria-label="Month" value={f.month} onChange={(e) => setF({ ...f, month: e.target.value })} className={`${inp} w-full`} /></label>
            <label className="space-y-1"><span className="font-medium text-ink-secondary">Amount</span>
              <input aria-label="Amount" inputMode="decimal" value={f.amount} onChange={(e) => setF({ ...f, amount: e.target.value })} className={`${inp} w-full`} /></label>
            <label className="space-y-1"><span className="font-medium text-ink-secondary">Source</span>
              <DirectorySelect dirKey="lead_source" value={f.source} onChange={(v) => setF({ ...f, source: v })} className={`${inp} w-full`} manageLink={false} /></label>
            <label className="space-y-1"><span className="font-medium text-ink-secondary">Campaign (optional)</span>
              <DirectorySelect dirKey="campaign" value={f.campaign} onChange={(v) => setF({ ...f, campaign: v })} className={`${inp} w-full`} placeholder="—" manageLink={false} /></label>
          </div>
          {err && <p role="alert" className="text-rose-600">{err}</p>}
          <div className="flex justify-start gap-2">
            <button type="button" onClick={save} disabled={busy} className={buttonClass("primary", "sm")}>Add spend</button>
            <button type="button" onClick={onClose} className={buttonClass("secondary", "sm")}>Close</button>
          </div>
          <div className="border-t border-slate-100 pt-3">
            <p className="font-semibold text-ink-primary mb-2">In this period</p>
            {items?.length === 0 && <p className="text-ink-tertiary">Nothing entered yet.</p>}
            <ul className="divide-y divide-slate-100">
              {items?.map((s) => (
                <li key={s.id} className="py-2 flex items-center gap-3">
                  <span className="w-16 text-ink-tertiary tabular-nums">{s.month}</span>
                  <span className="flex-1 text-ink-primary">{s.source}{s.campaign ? <span className="text-ink-tertiary"> · {s.campaign}</span> : null}</span>
                  <span className="tabular-nums font-semibold">{money(s.amount)}</span>
                  {canDelete && <button type="button" aria-label={`Remove ${s.source} ${s.month}`} onClick={() => remove(s.id)} className="text-ink-tertiary hover:text-rose-600"><M n="delete" c="text-sm" /></button>}
                </li>
              ))}
            </ul>
          </div>
        </div>
      </div>
    </div>
  );
}
