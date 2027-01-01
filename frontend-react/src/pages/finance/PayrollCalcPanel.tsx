import { Fragment, useEffect, useRef, useState } from "react";
import TeklySelect from "../../components/TeklySelect";
import { Link } from "react-router-dom";
import { M } from "../../components/Shell";
import SkeletonRows from "../../components/SkeletonRows";
import { api, getLocationScope, openAuthedDoc } from "../../api/client";
import { alertDialog, confirmDialog } from "../../lib/dialog";
import { useMe } from "../../context/Me";
import { money } from "../orders/types";
import EarningsBreakdown, { type BreakdownRule } from "./EarningsBreakdown";
import { Avatar } from "../orders/look";
import { clickableRow } from "../../lib/clickable";
import { Badge, type BadgeTone } from "../../components/Card";
import ControlButton, { controlClass } from "../../components/ControlButton";
import { BODY, HEAD, RowsFailed, TABLE, TableSheet, Toolbar } from "../../components/Sheet";
import { humanize } from "../../lib/humanize";
import { TEXT_BTN } from "../timesheets/parts";
import AdjustmentDialog from "./AdjustmentDialog";

/* Finance › Payroll calculation: the month's live pay per person, narrowed by location, role
   and employee. A row opens to the commissions behind it (rule → job → line item) plus the
   month's bonuses and penalties. Export downloads exactly what the filters show. */

export type PayrollRow = {
  employee_id: string; name?: string; position?: string; wage_type?: string; role_id?: string | null; location_id?: string | null;
  base_salary?: number; hourly_total?: number; commissions_total?: number; bonuses_total?: number; penalties_total?: number;
  computed_total?: number; accrual_status?: string | null;
};
type Detail = { breakdown: BreakdownRule[]; bonuses: { id: string; amount: number; note: string; date: string }[]; penalties: { id: string; amount: number; note: string; date: string }[] };
type Opt = { id: string; name: string };
export type PayrollFilters = { location_id: string; role_id: string; employee_id: string };

export function filterQuery(month: string, f: PayrollFilters) {
  const p = new URLSearchParams({ month });
  (Object.keys(f) as (keyof PayrollFilters)[]).forEach((k) => { if (f[k]) p.set(k, f[k]); });
  return p.toString();
}

const WAGE: Record<string, string> = { fixed: "Fixed", hourly: "Hourly", commission: "Commission only" };

/* Money cells stay neutral; a column only takes its colour when there is something in it,
   so a row of zeros reads as quiet rather than a wall of green and red. */
export function amountTone(v: number | null | undefined, tone: "gain" | "loss"): string {
  if (!Number(v)) return "text-ink-tertiary";
  return tone === "gain" ? "text-emerald-700" : "text-rose-600";
}

const ACCRUAL: Record<string, [string, BadgeTone]> = {
  accrued: ["Confirmed", "info"], paid: ["Paid", "success"],
  draft: ["Draft", "warning"], void: ["Voided", "neutral"],
};

const SEL = "glass-input max-w-[11rem] max-sm:max-w-none";

export default function PayrollCalcPanel({ month, onMonth, headerAction }: { month: string; onMonth: (m: string) => void; headerAction?: React.ReactNode }) {
  const { can, me } = useMe();
  const [filters, setFilters] = useState<PayrollFilters>({ location_id: "", role_id: "", employee_id: "" });
  const [rows, setRows] = useState<PayrollRow[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [locations, setLocations] = useState<Opt[]>([]);
  const [roles, setRoles] = useState<Opt[]>([]);
  const [people, setPeople] = useState<Opt[]>([]);
  const [open, setOpen] = useState<string | null>(null);
  const [details, setDetails] = useState<Record<string, Detail | "error">>({});
  const [exporting, setExporting] = useState(false);
  const [adjusting, setAdjusting] = useState<PayrollRow | null>(null);
  // The server refuses a bonus or penalty on your own pay unless you own the shop (assert_not_self).
  const ownPay = (id: string) => !!me && me.id === id && !me.is_owner && !me.is_shop_owner ? "You can't change your own pay. Ask the owner." : undefined;
  const mayBonus = can("can_create_bonuses"), mayPenalty = can("can_create_penalties");
  const mayAdjust = mayBonus || mayPenalty;   // neither right: the add button is left out (like Orderry)

  useEffect(() => {
    api.get<any>("/staff/locations").then((r) => setLocations((r.items || r || []).map((l: any) => ({ id: l.id, name: l.name })))).catch(() => setLocations([]));
    api.get<any>("/settings/rbac/roles").then((r) => setRoles((r.items || []).map((x: any) => ({ id: x.id, name: x.name })))).catch(() => setRoles([]));
  }, []);
  // The people list is everyone the payroll scope shows this month, before the other filters:
  // taken from the unfiltered load, fetched on its own only when the month changes under a filter.
  const [peopleMonth, setPeopleMonth] = useState("");
  const toPeople = (items: PayrollRow[]) => items.map((x) => ({ id: x.employee_id, name: x.name || "—" }));
  const unfiltered = !filters.location_id && !filters.role_id && !filters.employee_id;
  useEffect(() => {
    if (unfiltered || peopleMonth === month) return;
    api.get<{ items: PayrollRow[] }>(`/payroll/calculation?month=${month}`)
      .then((r) => { setPeople(toPeople(r.items || [])); setPeopleMonth(month); }).catch(() => setPeople([]));
  }, [month, unfiltered, peopleMonth]);
  useEffect(() => {
    let live = true;
    setRows(null); setErr(null); setOpen(null); setDetails({});
    api.get<{ items: PayrollRow[] }>(`/payroll/calculation?${filterQuery(month, filters)}`)
      .then((r) => { if (!live) return; setRows(r.items || []); if (unfiltered) { setPeople(toPeople(r.items || [])); setPeopleMonth(month); } })
      .catch((e: any) => { if (live) { setErr(e?.message || "Couldn't load payroll"); setRows([]); } });
    return () => { live = false; };
  }, [month, filters]);

  // Answers that come back after the month or filters changed belong to the old view: dropped.
  const view = useRef(""); view.current = filterQuery(month, filters);
  async function loadDetail(id: string) {
    const asked = view.current;
    setDetails((x) => { const n = { ...x }; delete n[id]; return n; });
    try { const d = await api.get<Detail>(`/payroll/calculation/detail?employee_id=${id}&month=${month}`); if (view.current === asked) setDetails((x) => ({ ...x, [id]: d })); }
    catch { if (view.current === asked) setDetails((x) => ({ ...x, [id]: "error" })); }
  }
  // After a bonus or penalty: the row's totals and its open breakdown, without closing it.
  async function refreshRow(id: string) {
    loadDetail(id);
    const asked = view.current;
    try { const r = await api.get<{ items: PayrollRow[] }>(`/payroll/calculation?${filterQuery(month, filters)}`); if (view.current === asked) setRows(r.items || []); }
    catch { /* the old figures stay until the next load */ }
  }
  const mayRemove = can("can_manage_payroll");
  async function removeEntry(p: PayrollRow, b: { id: string; note: string; amount: number }, kind: string) {
    if (!(await confirmDialog(`Remove this ${kind} of ${money(Math.abs(b.amount))}${b.note ? ` (${b.note})` : ""} from ${p.name || "this person"}'s pay?`, { title: `Remove ${kind}`, confirmLabel: "Remove" }))) return;
    try { await api.del(`/payroll/adjustment/${b.id}`); void refreshRow(p.employee_id); }
    catch (e: any) { alertDialog(e?.message || `The ${kind} wasn't removed.`); }
  }
  const entry = (p: PayrollRow, b: { id: string; note: string; amount: number }, kind: "bonus" | "penalty") => (
    <li key={b.id} className="flex items-baseline gap-3"><span className="min-w-0 flex-1 truncate">{b.note || (kind === "bonus" ? "Bonus" : "Penalty")}</span>
      <span className={`tabular-nums ${kind === "bonus" ? "text-emerald-700" : "text-rose-600"}`}>{kind === "bonus" ? "+" : "−"}{money(Math.abs(b.amount))}</span>
      {mayRemove && !ownPay(p.employee_id) && <button type="button" aria-label={`Remove ${kind}${b.note ? `: ${b.note}` : ""}`} onClick={() => removeEntry(p, b, kind)} className="hit44 text-label font-medium text-ink-tertiary hover:text-rose-600 hover:underline">Remove</button>}</li>
  );
  function toggle(id: string) {
    if (open === id) { setOpen(null); return; }
    setOpen(id);
    if (!details[id] || details[id] === "error") loadDetail(id);
  }
  async function exportCsv() {
    setExporting(true);
    // The file holds what the table shows: the location picked here, else the branch picked at the top.
    const f = { ...filters, location_id: filters.location_id || getLocationScope() };
    try { await openAuthedDoc(`/payroll/calculation/export.csv?${filterQuery(month, f)}`); }
    catch (e: any) { await alertDialog(`Could not export: ${e?.message || "try again"}`); }
    finally { setExporting(false); }
  }
  const set = (k: keyof PayrollFilters) => (e: React.ChangeEvent<HTMLSelectElement>) => setFilters((f) => ({ ...f, [k]: e.target.value }));
  const active = Object.values(filters).filter(Boolean).length;
  const total = (rows || []).reduce((s, r) => s + (r.computed_total || 0), 0);
  const none = { location_id: "", role_id: "", employee_id: "" };

  return (
    <div className="space-y-4">
      <Toolbar label="Payroll" right={<div role="group" aria-label="Payroll filters" className="flex flex-wrap items-center gap-2.5 max-sm:w-full max-sm:[&>*]:flex-1">
        {active > 0 && <button type="button" onClick={() => setFilters(none)} className={`${TEXT_BTN} whitespace-nowrap`}>Clear filters</button>}
        {locations.length > 1 && (
          <TeklySelect value={filters.location_id} onChange={set("location_id")} aria-label="Location" className={SEL}>
            <option value="">All locations</option>
            {locations.map((l) => <option key={l.id} value={l.id}>{l.name}</option>)}
          </TeklySelect>
        )}
        <TeklySelect value={filters.role_id} onChange={set("role_id")} aria-label="Role" className={SEL}>
          <option value="">All roles</option>
          {roles.map((r) => <option key={r.id} value={r.id}>{r.name}</option>)}
        </TeklySelect>
        <TeklySelect value={filters.employee_id} onChange={set("employee_id")} aria-label="Employee" className={SEL}>
          <option value="">Everyone</option>
          {people.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
        </TeklySelect>
      </div>}>
        <input type="month" value={month} onChange={(e) => e.target.value && onMonth(e.target.value)} aria-label="Month" className="glass-input w-44 text-ink-primary max-sm:w-full" />
        {headerAction}
        {can("can_export_payroll") && <ControlButton onClick={exportCsv} disabled={exporting || !rows?.length} icon={<M n="download" c="text-base text-ink-tertiary" />}>{exporting ? "Exporting…" : "Export"}</ControlButton>}
        {can("can_view_own_payroll") && can("can_view_own_compensation") && <Link to="/my-earnings" className={controlClass("plain")}><M n="payments" c="text-base text-ink-tertiary" />My earnings</Link>}
      </Toolbar>

      <TableSheet footer={rows && rows.length > 0 && (
        <p className="flex justify-between border-t border-hairline px-4 py-3 text-sm"><span className="text-ink-tertiary">{rows.length} {rows.length === 1 ? "person" : "people"}</span><span className="font-semibold tabular-nums text-ink-primary">{money(total)}</span></p>)}>
        <table className={`${TABLE} fit-phone sm:min-w-[680px] xl:min-w-[900px]`}>
          <thead><tr className={HEAD}>
            <th className="w-10"><span className="sr-only">Breakdown</span></th><th>Employee</th><th className="max-xl:hidden">Wage type</th>
            <th className="text-right max-sm:hidden">Base</th><th className="text-right max-sm:hidden">Hourly</th><th className="text-right max-sm:hidden">Commission</th>
            <th className="text-right max-sm:hidden">Bonus</th><th className="text-right max-sm:hidden">Penalty</th><th className="text-right">Total</th><th className="w-12"><span className="sr-only">Payslip</span></th>
          </tr></thead>
          <tbody className={BODY}>
            {!rows && <SkeletonRows cols={10} rows={4} />}
            {err && <RowsFailed cols={10} what="payroll" onRetry={() => setFilters((f) => ({ ...f }))} />}
            {rows?.length === 0 && !err && <tr><td colSpan={10} className="text-ink-tertiary">{active ? "Nobody matches these filters." : "No payroll data for this month."}</td></tr>}
            {rows?.map((p) => {
              const isOpen = open === p.employee_id;
              const d = details[p.employee_id];
              const acc = p.accrual_status ? ACCRUAL[p.accrual_status] : null;
              return (
                <Fragment key={p.employee_id}>
                  <tr className={`cursor-pointer hover:bg-slate-50`} {...clickableRow(() => toggle(p.employee_id))}>
                    <td className="!pr-0"><button type="button" aria-expanded={isOpen} aria-label={`${isOpen ? "Hide" : "Show"} breakdown for ${p.name || "employee"}`} onClick={(e) => { e.stopPropagation(); toggle(p.employee_id); }} className="hit44 grid h-7 w-7 place-items-center rounded-md text-ink-tertiary hover:bg-slate-100"><M n={isOpen ? "expand_more" : "chevron_right"} c="text-sm" /></button></td>
                    <td><span className="flex min-w-0 items-center gap-2.5"><Avatar name={p.name} personId={p.employee_id} size={28} /><span className="min-w-0"><span className="block truncate font-medium text-ink-primary">{p.name || "—"}</span><span className="block truncate text-xs text-ink-tertiary">{humanize(p.position || "") || "—"}</span></span>{acc && <Badge tone={acc[1]} size="sm">{acc[0]}</Badge>}</span></td>
                    <td className="whitespace-nowrap max-xl:hidden">{WAGE[p.wage_type || ""] || "—"}</td>
                    <td className={`text-right max-sm:hidden tabular-nums ${Number(p.base_salary) ? "" : "text-ink-tertiary"}`}>{money(p.base_salary)}</td>
                    <td className={`text-right max-sm:hidden tabular-nums ${Number(p.hourly_total) ? "" : "text-ink-tertiary"}`}>{money(p.hourly_total)}</td>
                    <td data-col="commission" className={`text-right max-sm:hidden tabular-nums ${amountTone(p.commissions_total, "gain")}`}>{money(p.commissions_total)}</td>
                    <td data-col="bonus" className={`text-right max-sm:hidden tabular-nums ${amountTone(p.bonuses_total, "gain")}`}>{money(p.bonuses_total)}</td>
                    <td data-col="penalty" className={`text-right max-sm:hidden tabular-nums ${amountTone(p.penalties_total, "loss")}`}>{money(p.penalties_total)}</td>
                    <td className="text-right font-medium tabular-nums text-ink-primary">{money(p.computed_total)}</td>
                    <td className="text-right"><button aria-label={`Print payslip for ${p.name || "employee"}`} onClick={(e) => { e.stopPropagation(); openAuthedDoc(`/print/payroll-statement/${p.employee_id}?month=${month}`).catch(() => alertDialog("Could not open payslip")); }} title="Print payslip" className="hit44 inline-grid h-8 w-8 place-items-center rounded-md text-ink-tertiary hover:text-ink-primary hover:bg-slate-100"><M n="print" c="text-base" /></button></td>
                  </tr>
                  {isOpen && (
                    <tr className="bg-slate-50/50">
                      <td colSpan={10} className="!p-0">
                        {!d && <div className="px-14 py-4 text-sm text-ink-tertiary">Loading the breakdown…</div>}
                        {d === "error" && <div className="px-14 py-4 text-sm text-rose-600" role="alert">Couldn't load the breakdown. <button className="font-semibold underline" onClick={() => loadDetail(p.employee_id)}>Try again</button></div>}
                        {d && d !== "error" && (
                          <>
                          <dl className="grid grid-cols-2 gap-x-4 gap-y-1.5 border-b border-hairline px-4 py-3 text-sm sm:hidden">
                            {([["Base", p.base_salary], ["Hourly", p.hourly_total], ["Commission", p.commissions_total], ["Bonus", p.bonuses_total], ["Penalty", p.penalties_total]] as const).map(([k, v]) => (
                              <div key={k} className="flex justify-between gap-2"><dt className="text-ink-tertiary">{k}</dt><dd className="tabular-nums text-ink-primary">{money(v)}</dd></div>))}
                          </dl>
                          <div className="grid lg:grid-cols-[2fr_1fr] gap-0 lg:divide-x divide-[rgb(var(--c-hairline))]">
                            <div><div className="px-4 pt-3 text-label font-medium text-ink-primary">Commissions</div><EarningsBreakdown rules={d.breakdown} /></div>
                            <div className="px-4 py-3">
                              <div className="flex items-center justify-between gap-2 mb-1.5">
                                <span className="text-label font-medium text-ink-primary">Bonuses and penalties</span>
                                {mayAdjust && <button type="button" onClick={() => setAdjusting(p)} disabled={!!ownPay(p.employee_id)} title={ownPay(p.employee_id)} className={controlClass("plain")}><M n="add" c="text-base" />Add bonus or penalty</button>}
                              </div>
                              {d.bonuses.length + d.penalties.length === 0 ? <div className="text-sm text-ink-tertiary">None this month.</div> : (
                                <ul className="space-y-1.5 text-sm">
                                  {d.bonuses.map((b) => entry(p, b, "bonus"))}
                                  {d.penalties.map((b) => entry(p, b, "penalty"))}
                                </ul>
                              )}
                            </div>
                          </div>
                          </>
                        )}
                      </td>
                    </tr>
                  )}
                </Fragment>
              );
            })}
          </tbody>
        </table>
      </TableSheet>
      {adjusting && (
        <AdjustmentDialog employeeId={adjusting.employee_id} name={adjusting.name || "this person"} month={month}
          mayBonus={mayBonus} mayPenalty={mayPenalty} onClose={() => setAdjusting(null)}
          onDone={() => { const id = adjusting.employee_id; setAdjusting(null); void refreshRow(id); }} />
      )}
    </div>
  );
}
