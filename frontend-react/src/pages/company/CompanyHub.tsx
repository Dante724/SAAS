import SkeletonRows from "../../components/SkeletonRows";
import { useEffect, useState } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import HomePage from "../home/HomePage";
import { landingRedirect, rememberHome, stayedOnHome } from "../home/landing";
import { useMe } from "../../context/Me";
import Shell, { M } from "../../components/Shell";
import { TableEmpty } from "../../components/EmptyState";
import { api } from "../../api/client";
import Pager from "../../components/Pager";
import { useServerPage } from "../../hooks/useServerPage";
import { useVisibleInterval } from "../../hooks/useVisibleInterval";
import { theadRowClass } from "../../components/Table";
import { fmtServerTime } from "../../lib/serverTime";
import { humanize } from "../../lib/humanize";
import { Avatar } from "../orders/look";
import { TAG } from "../orders/jobSheet";
import { Panel, onClock, type OnClock } from "../timesheets/parts";

const CO_PAGE = 50;


type Entry = {
  id: string; employee_id?: string; employee_name?: string; order_id?: string | null; order_number?: string | null; category?: string; state?: string;
  started_at?: string | null; ended_at?: string | null; duration_min?: number; running?: boolean; can_open?: boolean;
};

// Home = the company overview landing. Catalog (services/products/job kits) moved to
// its own section (/catalog); this page is no longer a hub-of-everything.
// Employee hours moved to Timesheets; Home is purely the overview now.
const hm = (min?: number) => {
  const m = Math.round(min ?? 0);
  return `${Math.floor(m / 60)}h ${m % 60}m`;
};

export default function CompanyHub() {
  // A role can open somewhere other than Home. That is where it lands on sign-in or when the app
  // is opened; clicking Home afterwards shows Home (it used to bounce straight back).
  const { me, loading } = useMe();
  const navigate = useNavigate();
  const { key } = useLocation();
  const go = landingRedirect(me?.home_route, key, stayedOnHome(me?.id));
  useEffect(() => {
    if (go) { rememberHome(false); navigate(go, { replace: true }); }
    else if (me) rememberHome(true, me.id);
  }, [go, me, navigate]);

  return (
    <Shell title="Home">
      <div className="flex-1 overflow-y-auto">
        {!go && !loading && <HomePage />}
      </div>
    </Shell>
  );
}

/* ── Employee hours tab ────────────────────────────────────────── */
const WHEN: Intl.DateTimeFormatOptions = { day: "numeric", month: "short", year: "numeric", hour: "numeric", minute: "2-digit" };
export function EmployeeHours() {
  // Who is on the clock is for people who manage time: the server refuses it to anyone else, and
  // gives them their own entries only.
  const { me, can } = useMe();
  const mayViewOthers = !!me && can("can_manage_payroll");
  const [roster, setRoster] = useState<OnClock[] | null>(null);
  const [rosterErr, setRosterErr] = useState(false);
  // Time entries page on the server (the API serves at most 200 rows per request).
  const ep = useServerPage<Entry>("/timeclock/entries", {}, { pageSize: CO_PAGE });
  const entries = ep.err ? null : ep.rows;
  useVisibleInterval(() => {
    api.get<Parameters<typeof onClock>[0]>("/timeclock/roster").then((r) => { setRoster(onClock(r)); setRosterErr(false); }).catch(() => setRosterErr(true));
  }, 30000, mayViewOthers);
  const kind = (e: Entry) => humanize(e.category || "") || "—";
  const state = (e: Entry) => e.running ? <span className={`${TAG} bg-blue-100 text-blue-900`}>Running</span> : e.state === "void" ? <span className={`${TAG} bg-slate-100 text-ink-tertiary`}>Void</span>
    : e.state === "approved" ? <span className={`${TAG} bg-green-100 text-green-900`}>Approved</span> : <span className={`${TAG} bg-slate-100 text-ink-secondary`}>Done</span>;
  const failed = <p className="p-4 text-sm text-rose-700">Couldn't load the time entries. <button onClick={ep.reload} className="font-medium underline">Try again</button></p>;
  return (
    <div className="space-y-4">
      {mayViewOthers && (
        <Panel title="On the clock now" note={roster?.length || undefined}>
          {!roster ? <p className="p-4 text-sm text-ink-tertiary">{rosterErr ? "Couldn't load who is on the clock." : "Loading…"}</p>
            : roster.length === 0 ? <p className="p-4 text-sm text-ink-tertiary">Nobody is clocked in.</p>
            : <ul className="flex flex-wrap gap-x-8 gap-y-3 px-4 py-3.5">
              {roster.map((r) => (
                <li key={r.employee_id} className="flex items-center gap-2.5">
                  <Avatar personId={r.employee_id} name={r.employee_name} size={28} />
                  <span><span className="block text-sm font-medium text-ink-primary">{r.employee_name}</span><span className="block text-xs text-ink-tertiary"><span className="font-medium tabular-nums text-emerald-700">{hm(r.elapsed_sec / 60)}</span>{r.doing && ` · ${r.doing}`}</span></span>
                </li>
              ))}
            </ul>}
        </Panel>
      )}
      <Panel title="Time entries" note={ep.total || undefined}>
        <ul className="divide-y divide-hairline sm:hidden">
          {ep.err ? <li>{failed}</li> : !entries ? <li className="p-4 text-sm text-ink-tertiary">Loading entries…</li> : entries.length === 0 && <li className="p-4 text-sm text-ink-tertiary">No time entries yet.</li>}
          {entries?.map((e) => (
            <li key={e.id} className="px-4 py-3">
              <div className="flex items-baseline justify-between gap-3 text-sm font-medium text-ink-primary"><span className="truncate">{e.employee_name || "—"}</span><span className="tabular-nums">{hm(e.duration_min)}</span></div>
              <div className="mt-1 flex items-center justify-between gap-3 text-xs text-ink-tertiary"><span>{[e.order_number || kind(e), fmtServerTime(e.started_at, WHEN)].filter(Boolean).join(" · ")}</span>{state(e)}</div>
            </li>
          ))}
        </ul>
        <div className="sheet-table hidden overflow-x-auto sm:block">
          <table className="w-full min-w-[720px] border-collapse text-left">
            <thead><tr className={theadRowClass}>
              <th>Employee</th><th>Work order</th><th>Type</th><th>Started</th><th className="text-right">Duration</th><th>Status</th>
            </tr></thead>
            <tbody className="divide-y divide-hairline">
              {ep.err ? <tr><td colSpan={6}>{failed}</td></tr> : !entries && <SkeletonRows cols={6} />}
              {entries?.length === 0 && <TableEmpty cols={6} icon={<M n="schedule" c="text-lg" />} title="No time entries yet." />}
              {entries?.map((e) => (
                <tr key={e.id} className="hover:bg-slate-50">
                  <td className="font-medium text-ink-primary"><span className="flex items-center gap-2.5"><Avatar personId={e.employee_id} name={e.employee_name} size={24} />{e.employee_name || "—"}</span></td>
                  <td className="tabular-nums">{e.order_number && e.can_open === false ? <span className="text-ink-primary">{e.order_number}</span> : e.order_number && e.order_id ? <Link to={`/orders?open=${encodeURIComponent(e.order_id)}`} className="font-medium text-primary hover:underline">{e.order_number}</Link> : <span className="text-ink-tertiary">—</span>}</td>
                  <td className="text-ink-secondary">{kind(e)}</td>
                  <td className="text-ink-secondary">{fmtServerTime(e.started_at, WHEN) || "—"}</td>
                  <td className="text-right font-medium tabular-nums text-ink-primary">{hm(e.duration_min)}</td>
                  <td>{state(e)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        {entries && ep.total > 0 && <Pager total={ep.total} page={ep.page} pageSize={CO_PAGE} onPage={ep.setPage} noun="time entries" sheet />}
      </Panel>
    </div>
  );
}
