import { useEffect, useMemo, useState } from "react";
import { api } from "../../api/client";
import DateField from "../../components/DateField";
import EmptyState from "../../components/EmptyState";
import { M } from "../../components/Shell";
import TeklySelect from "../../components/TeklySelect";
import { downloadSheet } from "../../lib/downloadSheet";
import { showNotice } from "../../lib/notice";
import { shopTodayDate, useShopTz } from "../../lib/shopTime";

// The Activity log's "All changes": every change to every record in a date range (the activity_log
// report, which left the Reports list so the shop has one Activity log). Same rows, rights and
// exports as before: date presets, branch, search, Excel and CSV of the rows on screen.

type Run = { columns: string[]; rows: (string | number)[][] };
type Loc = { id: string; name: string };

// Local-date ISO (YYYY-MM-DD), not toISOString(), which would shift a preset across midnight.
const iso = (d: Date) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
// Presets count from the SHOP's today (shopTodayDate), not this computer's: the report reads the
// dates on the shop's clock, so a shop already in tomorrow would otherwise miss today's changes.
const PRESETS: [string, () => [Date, Date]][] = [
  ["Today", () => { const d = shopTodayDate(); return [d, d]; }],
  ["This week", () => { const n = shopTodayDate(); const s = new Date(n); s.setDate(n.getDate() - ((n.getDay() + 6) % 7)); return [s, n]; }],
  ["This month", () => { const n = shopTodayDate(); return [new Date(n.getFullYear(), n.getMonth(), 1), n]; }],
  ["Last month", () => { const n = shopTodayDate(); return [new Date(n.getFullYear(), n.getMonth() - 1, 1), new Date(n.getFullYear(), n.getMonth(), 0)]; }],
];
// The report's "When" ("2026-12-11 23:03", already on the shop's clock) in the same words as the
// bulk changes above ("Dec 11, 11:03 PM").
export function whenText(v: string | number | null | undefined): string {
  const m = /^(\d{4})-(\d\d)-(\d\d)[ T](\d\d):(\d\d)/.exec(String(v ?? ""));
  if (!m) return v == null || v === "" ? "—" : String(v);
  const d = new Date(+m[1], +m[2] - 1, +m[3], +m[4], +m[5]);
  return d.toLocaleString(undefined, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
}
const PAGE = 50;

export default function AllChanges() {
  const tz = useShopTz();
  const [from, setFrom] = useState(() => { const [s] = PRESETS[2][1](); return iso(s); });
  const [to, setTo] = useState(() => iso(shopTodayDate()));
  const [touched, setTouched] = useState(false);
  // The shop's timezone can arrive after the first render: move the default range onto its day.
  useEffect(() => {
    if (!tz || touched) return;
    const [s, e] = PRESETS[2][1](); setFrom(iso(s)); setTo(iso(e));
  }, [tz]); // eslint-disable-line react-hooks/exhaustive-deps
  const [locs, setLocs] = useState<Loc[]>([]);
  const [locId, setLocId] = useState("");
  const [data, setData] = useState<Run | null>(null);
  const [denied, setDenied] = useState(false);
  const [q, setQ] = useState("");
  const [shown, setShown] = useState(PAGE);
  const [exporting, setExporting] = useState(false);

  useEffect(() => { api.get<any>("/staff/locations").then((r) => setLocs(r.items || r || [])).catch(() => setLocs([])); }, []);
  useEffect(() => {
    if (!from || !to) return;
    let live = true;
    setData(null); setShown(PAGE);
    const qs = new URLSearchParams({ date_from: from, date_to: to });
    if (locId) qs.set("location_id", locId);
    api.get<Run>(`/reports/run/activity_log?${qs}`)
      .then((r) => { if (live) { setDenied(false); setData({ columns: r.columns || [], rows: r.rows || [] }); } })
      .catch((e: any) => { if (!live) return; if (e?.status === 403) setDenied(true); else showNotice(e?.message || "Couldn't load the changes."); setData({ columns: [], rows: [] }); });
    return () => { live = false; };
  }, [from, to, locId]);

  const rows = useMemo(() => {
    const all = data?.rows || [];
    const needle = q.trim().toLowerCase();
    return needle ? all.filter((r) => r.some((c) => String(c ?? "").toLowerCase().includes(needle))) : all;
  }, [data, q]);

  async function exportRows(fmt: "xlsx" | "csv") {
    if (!data) return;
    setExporting(true);
    try { await downloadSheet([data.columns, ...rows.map((r) => r.map((c) => (c == null ? "" : c)))], fmt, `activity_log_${from}_${to}`); }
    catch (e: any) { showNotice(e?.message || "Export failed"); }
    finally { setExporting(false); }
  }

  const presetOn = (fn: () => [Date, Date]) => { const [s, e] = fn(); return iso(s) === from && iso(e) === to; };

  return (
    <section className="bg-white rounded-2xl border border-slate-200/90 shadow-clay-card" aria-label="All changes">
      <div className="px-5 py-4 border-b border-slate-100 space-y-3">
        <div className="min-w-0">
          <h2 className="text-sm font-semibold text-ink-primary">All changes</h2>
          <p className="text-xs text-ink-tertiary">Every change to work orders, customers, stock and money, newest first.</p>
        </div>
        <div className="flex flex-wrap items-center gap-2 text-xs">
          <div className="flex flex-wrap items-center gap-1.5">
            {PRESETS.map(([label, fn]) => (
              <button key={label} type="button" aria-pressed={presetOn(fn)} onClick={() => { const [s, e] = fn(); setTouched(true); setFrom(iso(s)); setTo(iso(e)); }}
                className={`px-2.5 py-1 rounded-full text-2xs font-semibold transition-colors ${presetOn(fn) ? "bg-blue-50 text-primary" : "text-ink-secondary bg-slate-100 hover:bg-blue-50 hover:text-primary"}`}>{label}</button>
            ))}
          </div>
          <div className="ml-auto flex flex-wrap items-center gap-2">
            {locs.length > 1 && (
              <TeklySelect aria-label="Location" value={locId} onChange={(e) => setLocId(e.target.value)} className="glass-input px-2.5 py-1.5 rounded-lg">
                <option value="">All locations</option>
                {locs.map((l) => <option key={l.id} value={l.id}>{l.name}</option>)}
              </TeklySelect>
            )}
            <DateField mode="date" value={from} onChange={(v) => { setTouched(true); setFrom(v); }} className="w-36" label="From" />
            <span className="text-ink-tertiary">→</span>
            <DateField mode="date" value={to} onChange={(v) => { setTouched(true); setTo(v); }} className="w-36" label="To" />
            <input value={q} onChange={(e) => { setQ(e.target.value); setShown(PAGE); }} placeholder="Search changes…" aria-label="Search changes" className="glass-input px-2.5 py-1.5 rounded-lg w-44" />
            <button type="button" disabled={exporting || !rows.length} onClick={() => exportRows("xlsx")} className="px-2.5 py-1.5 rounded-lg font-semibold text-emerald-700 bg-emerald-50 hover:bg-emerald-100 flex items-center gap-1 disabled:opacity-50"><M n="table_view" c="text-sm" />Excel</button>
            <button type="button" disabled={exporting || !rows.length} onClick={() => exportRows("csv")} className="px-2.5 py-1.5 rounded-lg font-semibold text-ink-secondary bg-slate-100 hover:bg-slate-200 flex items-center gap-1 disabled:opacity-50"><M n="download" c="text-sm" />CSV</button>
          </div>
        </div>
      </div>
      {denied ? (
        <p className="px-5 py-6 text-xs text-ink-tertiary">You don't have the right to see every change. Ask the shop owner for the Reports right.</p>
      ) : data === null ? (
        <p className="px-5 py-6 text-xs text-ink-tertiary">Loading…</p>
      ) : rows.length === 0 ? (
        <EmptyState size="section" icon={<M n="history" c="text-lg" />} title={q ? "No changes match your search." : "No changes in these dates."} />
      ) : (
        <>
          <table className="w-full text-xs" data-testid="all-changes">
            <thead className="bg-slate-50 text-ink-tertiary">
              <tr>{data.columns.map((c) => <th key={c} className="text-left font-semibold px-5 py-2">{c === "Entity" ? "Record" : c === "Event" ? "What happened" : c}</th>)}</tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {rows.slice(0, shown).map((r, i) => (
                <tr key={i}>
                  {r.map((c, ci) => (
                    <td key={ci} className={`px-5 py-2 ${ci === 0 ? "whitespace-nowrap tabular-nums text-ink-secondary" : ci === 1 ? "text-ink-secondary capitalize" : "text-ink-primary"}`}>{ci === 0 ? whenText(c) : c === "" || c == null ? "—" : String(c)}</td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
          <div className="px-5 py-3 border-t border-slate-100 flex items-center gap-3 text-xs text-ink-tertiary">
            {shown < rows.length && (
              <button type="button" onClick={() => setShown((n) => n + PAGE)} className="font-semibold text-primary hover:underline">Show more</button>
            )}
            <span>Showing {Math.min(shown, rows.length)} of {rows.length}{rows.length >= 500 && !q ? " (the newest 500; pick fewer days to see older ones)" : ""}</span>
          </div>
        </>
      )}
    </section>
  );
}
