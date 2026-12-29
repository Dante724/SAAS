import SkeletonRows from "../../components/SkeletonRows";
import { useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";
import Shell, { M } from "../../components/Shell";
import { useDebounced, useServerPage } from "../../hooks/useServerPage";
import AssetDrawer from "../orders/AssetDrawer";
import { useTerminology, assetNoun } from "../../lib/useTerminology";
import Pager from "../../components/Pager";
import AssetStateTabs, { AssetCounts, useAssetState } from "../../components/AssetStateTabs";
import { clickableRow } from "../../lib/clickable";
import ImportDrawer from "../../components/ImportDrawer";
import { useMe } from "../../context/Me";
import { theadRowClass } from "../../components/Table";

type Asset = { id: string; asset_status?: string; asset_type?: string; asset_label?: string; template_key?: string; brand?: string; model?: string; serial?: string; imei?: string; vin?: string; hin?: string; owner_type?: string; owner_name?: string; condition?: string; order_count?: number };

export default function AssetsHub() {
  const term = useTerminology();
  const [err, setErr] = useState<string | null>(null);
  const [open, setOpen] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const [importing, setImporting] = useState(false);
  const { can } = useMe();
  const [q, setQ] = useState("");
  const PAGE_SIZE = 50;

  // Searched and paged on the server (the API serves at most 200 rows per request).
  const dq = useDebounced(q.trim());
  const [state, setState] = useAssetState();
  const sp_ = useServerPage<Asset, { counts?: AssetCounts }>("/assets", { search: dq || undefined, state }, { pageSize: PAGE_SIZE });
  const rows = sp_.rows;
  useEffect(() => { setErr(sp_.err); }, [sp_.err]);
  const reload = () => sp_.reload();
  // deep-open from a scan (?open=<asset id>): open the drawer, then clear the param
  const [sp, setSp] = useSearchParams();
  useEffect(() => {
    const id = sp.get("open");
    if (id) { setOpen(id); setSp((p) => { p.delete("open"); return p; }, { replace: true }); }
  }, []); // eslint-disable-line
  const total = sp_.total;
  const page = sp_.page, setPage = sp_.setPage;
  const pageRows = rows || [];

  return (
    <Shell title={term.assets}>
      <div className="flex-1 overflow-y-auto p-6 space-y-4">
        <div className="bg-white rounded-2xl border border-slate-200/90 shadow-clay-sm p-3.5 flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2">
            <button aria-label={`New ${term.asset.toLowerCase()}`} onClick={() => setCreating(true)} className="hit44 px-4 min-h-9 py-1 rounded-xl bg-primary text-white text-xs font-semibold shadow-clay-sm hover:brightness-110 flex items-center gap-1.5 transition-all"><M n="add" c="text-sm font-semibold" />{term.asset}</button>
            {can("can_view_asset_info") && <button onClick={() => setImporting(true)} className="hit44 px-4 min-h-9 py-1 rounded-xl bg-white border border-slate-200 text-ink-secondary text-xs font-semibold hover:bg-slate-50 flex items-center gap-1.5"><M n="upload" c="text-sm" />Import</button>}
          </div>
          <div className="flex flex-wrap items-center gap-3">
            <AssetStateTabs value={state} onChange={setState} counts={sp_.extra?.counts} />
            <div className="relative w-full sm:w-72"><M n="search" c="absolute left-2.5 top-2 text-ink-tertiary text-sm" /><input value={q} onChange={(e) => setQ(e.target.value)} aria-label={`Search ${term.assets.toLowerCase()}`} className="glass-input h-9 w-full pl-8 pr-3 text-xs rounded-xl font-medium" placeholder="Name, serial, VIN, IMEI or owner…" /></div>
          </div>
        </div>
        <div className="bg-white rounded-2xl border border-slate-200/90 shadow-clay-sm overflow-hidden">
          <table className="w-full text-left border-collapse text-xs">
            <thead><tr className={theadRowClass}>
              <th className="py-3 px-4">Type</th><th className="py-3 px-4">{term.asset}</th><th className="py-3 px-4">Serial / VIN / IMEI</th>
              <th className="py-3 px-4">Owner</th><th className="py-3 px-4">Condition</th><th className="py-3 px-4">Orders</th><th className="py-3 px-4 w-12 text-center">Action</th>
            </tr></thead>
            <tbody className="divide-y divide-slate-100 font-medium text-ink-secondary">
              {err && <tr><td colSpan={7} className="py-6 px-4 text-status-overdue-ink">Error: {err}</td></tr>}
              {!rows && !err && <SkeletonRows cols={7} />}
              {rows && rows.length === 0 && !err && <tr><td colSpan={7} className="py-6 px-4 text-ink-tertiary">{dq ? `Nothing matches “${dq}”.` : state === "written_off" ? `No written-off ${term.assets.toLowerCase()}.` : `No ${term.assets.toLowerCase()} yet.`}</td></tr>}
              {pageRows.map((a) => (
                <tr key={a.id} className="hover:bg-blue-50/40 cursor-pointer transition-colors group" {...clickableRow(() => setOpen(a.id))}>
                  <td className="py-3 px-4 text-ink-tertiary">{a.asset_type && a.asset_type !== "Device" ? a.asset_type : assetNoun(a, term)}</td>
                  <td className="py-3 px-4 font-semibold text-ink-primary">{[a.brand, a.model].filter(Boolean).join(" ") || "—"}{a.asset_status === "written_off" && <span className="ml-2 px-1.5 py-0.5 rounded text-xs font-semibold bg-slate-100 text-ink-tertiary border border-slate-200">Written off</span>}</td>
                  <td className="py-3 px-4 font-mono text-xs">{a.imei || a.serial || a.vin || a.hin || "—"}</td>
                  <td className="py-3 px-4"><span className="px-2.5 py-1 rounded-full text-xs font-semibold bg-blue-100 text-blue-800 border border-blue-200">{a.owner_type === "company" ? "Company" : a.owner_name || "Customer"}</span></td>
                  <td className="py-3 px-4">{a.condition || "—"}</td>
                  <td className="py-3 px-4 tabular-nums font-semibold text-ink-primary">{a.order_count ?? 0}</td>
                  <td className="py-3 px-4 text-center"><button aria-label="Next" className="p-1.5 rounded text-ink-tertiary hover:text-ink-primary hover:bg-slate-100"><M n="chevron_right" c="text-sm" /></button></td>
                </tr>
              ))}
            </tbody>
          </table>
          {rows && total > 0 && <Pager total={total} page={page} pageSize={PAGE_SIZE} onPage={setPage} noun={term.assets.toLowerCase()} />}
        </div>
      </div>
      {open && <AssetDrawer assetId={open} onClose={() => setOpen(null)} onSaved={reload} />}
      {creating && <AssetDrawer onClose={() => setCreating(false)} onSaved={reload} />}
      {importing && <ImportDrawer kind="assets" onClose={() => setImporting(false)} onDone={reload} />}
    </Shell>
  );
}
