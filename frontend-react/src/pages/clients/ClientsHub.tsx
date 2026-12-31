import SkeletonRows from "../../components/SkeletonRows";
import { humanize } from "../../lib/humanize";
import { useEffect, useRef, useState } from "react";
import Shell, { M } from "../../components/Shell";
import { api } from "../../api/client";
import { downloadSheet } from "../../lib/downloadSheet";
import { isoDate } from "../../lib/localDate";
import { money } from "../orders/types";
import ClientDrawer from "../orders/ClientDrawer";
import NewClientDrawer from "../../components/NewClientDrawer";
import BulkPrintDialog from "../../components/BulkPrintDialog";
import { Supplier } from "../inventory/types";
import SupplierDrawer from "./SupplierDrawer";
import { useTerminology } from "../../lib/useTerminology";
import Pager from "../../components/Pager";
import DataTable, { useColumnPrefs, type ColumnDef } from "../../components/DataTable";
import { useClientSort, TableCount } from "../../components/Table";
import { useDebounced, useServerPage } from "../../hooks/useServerPage";
import { confirmDialog } from "../../lib/dialog";
import { showNotice } from "../../lib/notice";
import TagFilterChip from "./TagFilterChip";
import { useMe } from "../../context/Me";
import { Avatar } from "../orders/look";
import { MoreMenu, btnGhost, btnPrimary } from "../invoices/billing";
import { hueText, tint } from "../../lib/tint";
import ImportDrawer from "../../components/ImportDrawer";

type Client = { id: string; name?: string; phone?: string; email?: string; loyalty_tier?: string; balance?: number; devices?: any[]; order_count?: number };
type Tab = "clients" | "suppliers";

/* Tier is an exception worth seeing (VIP, gold, silver), so it only shows when a client has
   one; "standard" or no tier reads as a quiet dash. */
const TIER_HUE: Record<string, string> = { vip: "#7F77DD", gold: "#BA7517", silver: "#64748b" };
export function TierPill({ tier }: { tier?: string | null }) {
  const k = (tier || "").trim().toLowerCase();
  if (!k || k === "standard") return <span className="text-ink-placeholder">—</span>;
  const hue = TIER_HUE[k] || "#378ADD";
  return <span className="inline-flex items-center px-2 py-0.5 rounded-full text-[11px] font-semibold whitespace-nowrap" style={{ background: tint(hue), color: hueText(hue) }}>{k === "vip" ? "VIP" : humanize(tier)}</span>;
}

export default function ClientsHub() {
  const term = useTerminology();
  const { can } = useMe();
  const [tab, setTab] = useState<Tab>("clients");
  const [importing, setImporting] = useState<"clients" | "suppliers" | null>(null);
  const [suppliers, setSuppliers] = useState<Supplier[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [q, setQ] = useState("");
  const [openClient, setOpenClient] = useState<string | null>(null);
  const [newClient, setNewClient] = useState(false);
  const [newSupplier, setNewSupplier] = useState(false);
  const [openSupplier, setOpenSupplier] = useState<Supplier | null>(null);
  const [sel, setSel] = useState<Set<string>>(new Set());
  const [bulkBusy, setBulkBusy] = useState(false);
  const [printDlg, setPrintDlg] = useState(false);
  const [printIds, setPrintIds] = useState<string[] | null>(null);   // one row's "Print label", else the selection
  const [mergePrev, setMergePrev] = useState<any>(null);
  const [merged, setMerged] = useState<{ logId: string; targetName: string; count: number } | null>(null);
  const [ctxMenu, setCtxMenu] = useState<{ x: number; y: number } | null>(null);
  const ctxRef = useRef<HTMLDivElement>(null);
  useEffect(() => { if (!ctxMenu) return; const h = (e: MouseEvent) => { if (ctxRef.current && !ctxRef.current.contains(e.target as Node)) setCtxMenu(null); }; document.addEventListener("mousedown", h); return () => document.removeEventListener("mousedown", h); }, [ctxMenu]);

  // Clients page on the server (search included); suppliers are few and stay client-side.
  const dq = useDebounced(q.trim());
  const [tagId, setTagId] = useState<string | null>(null);
  const cp = useServerPage<Client>("/clients", { search: dq || undefined, tag: tagId || undefined }, { pageSize: 50 });
  const rows = cp.rows;
  useEffect(() => { setErr(cp.err); }, [cp.err]);   // clears once a later page or filter loads
  function loadClients() { cp.reload(); }
  function loadSuppliers() {
    api.get<{ items: Supplier[] }>("/suppliers").then((r) => setSuppliers(r.items || [])).catch(() => setSuppliers([]));
  }
  useEffect(() => { if (tab === "suppliers" && !suppliers) loadSuppliers(); }, [tab]);

  const cRows = rows ?? [];
  const sRows = (suppliers ?? []).filter((s) => !q || [s.name, s.contact_name, s.phone, s.email].some((v) => (v || "").toLowerCase().includes(q.toLowerCase())));
  // Numbered pagination — one shared page (Clients and Suppliers tabs never show at once).
  const PAGE_SIZE = 50;
  const [listPage, setListPage] = useState(1);
  useEffect(() => { setListPage(1); }, [tab, q]);
  const pageC = cRows;
  const sPages = Math.max(1, Math.ceil(sRows.length / PAGE_SIZE));
  const pageS = sRows.slice((Math.min(listPage, sPages) - 1) * PAGE_SIZE, Math.min(listPage, sPages) * PAGE_SIZE);

  const allSel = cRows.length > 0 && cRows.every((c) => sel.has(c.id));
  function toggle(id: string) { const n = new Set(sel); n.has(id) ? n.delete(id) : n.add(id); setSel(n); }
  function toggleAll() { const n = new Set(sel); cRows.forEach((c) => (allSel ? n.delete(c.id) : n.add(c.id))); setSel(n); }
  function clearSel() { setSel(new Set()); }

  const clientColDefs: ColumnDef<any>[] = [
    { key: "sel", label: <input type="checkbox" aria-label="Select all" checked={allSel} onChange={toggleAll} />, width: 40, resizable: false, draggable: false, render: (c: any) => <span onClick={(e: React.MouseEvent) => e.stopPropagation()}><input type="checkbox" aria-label="Select row" checked={sel.has(c.id)} onChange={() => toggle(c.id)} /></span> },
    { key: "client_number", label: "#", sortField: "client_number", num: true, width: 60, render: (c: any) => <span className="tabular-nums text-ink-tertiary">{c.client_number ?? ""}</span> },
    { key: "name", label: "Client", sortField: "name", width: 200, render: (c: any) => <span className="flex items-center gap-2.5 min-w-0"><Avatar name={/\p{L}/u.test(c.name || "") ? c.name : null} size={26} /><span className="font-semibold text-ink-primary truncate">{c.name || "\u2014"}</span></span> },
    { key: "phone", label: "Phone", width: 130, render: (c: any) => <span className="tabular-nums whitespace-nowrap">{c.phone || "\u2014"}</span> },
    { key: "email", label: "Email", width: 180, render: (c: any) => <span className="text-ink-tertiary">{c.email || "\u2014"}</span> },
    { key: "tier", label: "Tier", width: 90, render: (c: any) => <TierPill tier={c.loyalty_tier} /> },
    { key: "balance", label: "Balance", sortField: "balance", num: true, width: 110, render: (c: any) => <span className="tabular-nums font-semibold text-ink-primary">{money(c.balance ?? 0)}</span> },
    { key: "assets", label: term.assets, width: 80, render: (c: any) => <span className="tabular-nums font-semibold text-ink-primary">{c.devices?.length ?? 0}</span> },
    { key: "orders", label: "Orders", sortField: "order_count", width: 80, render: (c: any) => <span className="tabular-nums font-semibold text-ink-primary">{c.order_count ?? 0}</span> },
    { key: "actions", label: "", width: 48, resizable: false, draggable: false, render: (c: any) => <span onClick={(e: React.MouseEvent) => e.stopPropagation()}><MoreMenu label={"More actions for " + (c.name || "client")} items={[
      { label: "Open", icon: "open_in_new", onClick: () => setOpenClient(c.id) },
      { label: "Print label", icon: "print", onClick: () => { setPrintIds([c.id]); setPrintDlg(true); } },
      { label: "Delete", icon: "delete", danger: true, onClick: () => deleteOne(c) },
    ]} /></span> },
  ];
  const cSort = useClientSort<any>({ field: "name", dir: "asc" });
  const cColPrefs = useColumnPrefs("clients-list", clientColDefs);
  const sortedPageC = cSort.sorted(pageC, (row: any, field: string) => row[field]);

  const supplierColDefs: ColumnDef<Supplier>[] = [
    { key: "name", label: "Supplier", sortField: "name", width: 200, render: (s) => <span className="font-semibold text-ink-primary">{s.name || "\u2014"}</span> },
    { key: "contact", label: "Contact", width: 150, render: (s) => <>{(s as any).contact_name || "\u2014"}</> },
    { key: "phone", label: "Phone", width: 130, render: (s) => <span className="tabular-nums">{s.phone || "\u2014"}</span> },
    { key: "email", label: "Email", width: 180, render: (s) => <span className="text-ink-tertiary">{s.email || "\u2014"}</span> },
    { key: "lead_days", label: "Lead days", sortField: "lead_days", num: true, width: 100, render: (s) => <span className="tabular-nums">{(s as any).lead_days ?? "\u2014"}</span> },
    { key: "balance", label: "Balance", sortField: "balance", num: true, width: 110, render: (s) => <span className="tabular-nums font-semibold text-ink-primary">{money((s as any).balance ?? 0)}</span> },
  ];
  const sSort = useClientSort<Supplier>({ field: "name", dir: "asc" });
  const sColPrefs = useColumnPrefs("suppliers-list", supplierColDefs);
  const sortedPageS = sSort.sorted(pageS, (row: any, field: string) => row[field]);

  async function bulkDelete() {
    if (!(await confirmDialog(`Delete ${sel.size} contact(s)? This cannot be undone.`, { danger: true, confirmLabel: "Delete" }))) return;
    setBulkBusy(true);
    try { const count = sel.size; for (const id of sel) await api.del(`/clients/${id}`); clearSel(); loadClients(); showNotice(`${count} contact${count === 1 ? "" : "s"} deleted`); }
    catch (e: any) { setErr(e.message || "Bulk delete failed"); }
    finally { setBulkBusy(false); }
  }
  async function deleteOne(c: Client) {
    if (!(await confirmDialog(`Delete ${c.name || "this contact"}? This cannot be undone.`, { danger: true, confirmLabel: "Delete" }))) return;
    try { await api.del(`/clients/${c.id}`); const n = new Set(sel); n.delete(c.id); setSel(n); loadClients(); }
    catch (e: any) { setErr(e.message || "Delete failed"); }
  }
  async function bulkMerge() {
    const ids = [...sel];
    if (ids.length < 2) return;
    setBulkBusy(true);
    try { const p = await api.post<any>("/clients/merge/preview", { target_id: ids[0], source_ids: ids.slice(1) }); setMergePrev(p); }
    catch (e: any) { setErr(e.message || "Could not preview merge"); }
    finally { setBulkBusy(false); }
  }
  async function confirmMerge() {
    if (!mergePrev) return;
    setBulkBusy(true);
    try {
      const res = await api.post<any>("/clients/merge", { target_id: mergePrev.target.id, source_ids: mergePrev.sources.map((s: any) => s.id) });
      setMerged({ logId: res.merge_log_id, targetName: mergePrev.target.name, count: mergePrev.sources.length });
      setMergePrev(null); clearSel(); loadClients();
    } catch (e: any) { setErr(e.message || "Merge failed"); }
    finally { setBulkBusy(false); }
  }
  async function undoMerge() {
    if (!merged) return;
    setBulkBusy(true);
    try { await api.post(`/clients/merge/${merged.logId}/undo`, {}); setMerged(null); loadClients(); }
    catch (e: any) { setErr(e.message || "Undo failed"); }
    finally { setBulkBusy(false); }
  }
  function bulkExport() {
    const chosen = [...sel].map((id) => cp.seen.get(id)).filter(Boolean) as Client[];
    const head = ["Name", "Phone", "Email", "Tier", "Balance", "Orders"];
    const body = chosen.map((c) => [c.name ?? "", c.phone ?? "", c.email ?? "", c.loyalty_tier || "Standard", c.balance ?? 0, c.order_count ?? 0]);
    downloadSheet([head, ...body], "csv", `contacts-${isoDate()}`);
    showNotice(`Exported ${chosen.length} contact${chosen.length === 1 ? "" : "s"}`);
  }

  return (
    <Shell title="Contacts">
      {importing && <ImportDrawer kind={importing} onClose={() => setImporting(null)} onDone={() => { if (importing === "clients") loadClients(); else loadSuppliers(); }} />}
      <div className="flex-1 overflow-y-auto">
        <div className="px-6 pt-4 flex items-center gap-1 border-b border-slate-200/70">
          {(["clients", "suppliers"] as Tab[]).map((t) => (
            <button key={t} onClick={() => { setTab(t); clearSel(); }}
              className={`px-3 py-2 text-sm font-semibold rounded-t-lg -mb-px border-b-2 capitalize ${tab === t ? "text-primary border-primary" : "text-ink-tertiary border-transparent hover:text-ink-primary"}`}>
              {t}
            </button>
          ))}
        </div>

        <div className="p-6 space-y-4">
          <div className="bg-white rounded-2xl border border-slate-200/90 shadow-clay-sm p-3.5 flex flex-wrap items-center justify-between gap-3">
            {tab === "clients"
              ? <div className="flex items-center gap-2">
                  {can("can_create_clients") && <button onClick={() => setNewClient(true)} className={btnPrimary}><M n="add" c="text-sm" />New client</button>}
                  {can("can_create_clients") && <button onClick={() => setImporting("clients")} className={`${btnGhost} bg-white`}><M n="upload" c="text-sm" />Import</button>}
                </div>
              : <div className="flex items-center gap-2">
                  <button onClick={() => setNewSupplier(true)} className={btnPrimary}><M n="add" c="text-sm" />New supplier</button>
                  {can("can_manage_inventory") && <button onClick={() => setImporting("suppliers")} className={`${btnGhost} bg-white`}><M n="upload" c="text-sm" />Import</button>}
                </div>}
            <div className="flex flex-wrap items-center gap-2 w-full sm:w-auto">
              {tab === "clients" && <TagFilterChip value={tagId} onChange={(id) => { setTagId(id); clearSel(); }} />}
              <div className="relative w-full sm:w-72"><M n="search" c="absolute left-2.5 top-1/2 -translate-y-1/2 text-ink-tertiary text-sm pointer-events-none" /><input value={q} onChange={(e) => setQ(e.target.value)} aria-label="Search contacts" className="w-full h-9 bg-white border border-slate-200 rounded-lg pl-8 pr-3 text-xs text-ink-primary placeholder:text-ink-placeholder outline-none focus:border-primary focus:ring-2 focus:ring-primary/10" placeholder="Search name, phone or email…" /></div>
            </div>
          </div>

          {tab === "clients" && merged && (
            <div className="bg-emerald-50 rounded-2xl border border-emerald-200 shadow-clay-sm px-4 py-2.5 flex items-center gap-2 text-xs font-semibold">
              <M n="check_circle" c="text-sm text-emerald-600" />
              <span className="text-emerald-800">Merged {merged.count} contact{merged.count === 1 ? "" : "s"} into {merged.targetName}.</span>
              <div className="flex-1" />
              <button onClick={undoMerge} disabled={bulkBusy} className="px-3 py-1.5 rounded-lg bg-white border border-emerald-300 text-emerald-700 hover:bg-emerald-50 disabled:opacity-50 flex items-center gap-1"><M n="history" c="text-sm" />Undo</button>
              <button aria-label="Close" onClick={() => setMerged(null)} className="px-2 py-1.5 rounded-lg hover:bg-emerald-100 text-emerald-700"><M n="close" c="text-sm" /></button>
            </div>
          )}

          {tab === "clients" && (
            <div className="bg-white rounded-2xl border border-slate-200/90 shadow-clay-sm overflow-hidden">
              {!rows && !err ? (
                <SkeletonRows cols={9} />
              ) : err ? (
                <div className="py-6 px-4 text-status-overdue-ink text-xs">Error: {err}</div>
              ) : (
                <DataTable
                  columns={cColPrefs.columns}
                  columnWidths={cColPrefs.columnWidths}
                  onResize={cColPrefs.onResize}
                  onReorder={cColPrefs.onReorder}
                allColumns={cColPrefs.allColumns}
                hidden={cColPrefs.hidden}
                onToggleColumn={cColPrefs.toggleColumn}
                  rows={sortedPageC}
                  rowKey={(c: any) => c.id}
                  sort={cSort.sort}
                  onSort={cSort.onSort}
                  onRowClick={(c: any) => setOpenClient(c.id)}
                  onRowContextMenu={(c: any, e: React.MouseEvent) => { if (sel.has(c.id) && sel.size > 0) { e.preventDefault(); setCtxMenu({ x: e.clientX, y: e.clientY }); } }}
                  rowClassName={(c: any) => sel.has(c.id) ? "bg-primary/5" : ""}
                  emptyState={
                    tagId || dq ? <div className="py-10 px-4 text-center text-ink-tertiary">{tagId ? "No clients with this tag." : "No clients found."}</div> : (
                      <div className="py-10 px-4 text-center space-y-3">
                        <p className="text-ink-secondary">No clients yet. Add one or import a CSV to start.</p>
                        {can("can_create_clients") && <button onClick={() => setNewClient(true)} className={btnPrimary}><M n="add" c="text-sm" />New client</button>}
                      </div>
                    )
                  }
                />
              )}
              {sel.size > 0 && (
                <div className="flex items-center gap-1.5 px-4 py-2 text-xs text-primary bg-primary/5 border-t border-primary/10">
                  <M n="info" c="text-sm" />
                  <span><span className="font-bold">{sel.size}</span> selected — right-click for actions</span>
                  <button onClick={clearSel} className="ml-auto p-0.5 text-primary/50 hover:text-primary"><M n="close" c="text-sm" /></button>
                </div>
              )}
              <TableCount total={cp.total} noun="clients" />
              {rows && cRows.length > 0 && <Pager total={cp.total} page={cp.page} pageSize={cp.pageSize} onPage={cp.setPage} noun="clients" />}
            </div>
          )}

          {tab === "suppliers" && (
            <div className="bg-white rounded-2xl border border-slate-200/90 shadow-clay-sm overflow-hidden">
              {!suppliers ? (
                <SkeletonRows cols={6} />
              ) : (
                <DataTable<Supplier>
                  columns={sColPrefs.columns}
                  columnWidths={sColPrefs.columnWidths}
                  onResize={sColPrefs.onResize}
                  onReorder={sColPrefs.onReorder}
                allColumns={sColPrefs.allColumns}
                hidden={sColPrefs.hidden}
                onToggleColumn={sColPrefs.toggleColumn}
                  rows={sortedPageS}
                  rowKey={(s) => s.id}
                  sort={sSort.sort}
                  onSort={sSort.onSort}
                  onRowClick={(s) => s.client_id ? setOpenClient(s.client_id) : setOpenSupplier(s)}
                  emptyState={<div className="py-6 px-4 text-ink-tertiary">No suppliers yet.</div>}
                />
              )}
              <TableCount total={sRows.length} noun="suppliers" />
              {suppliers && sRows.length > 0 && <Pager total={sRows.length} page={Math.min(listPage, sPages)} pageSize={PAGE_SIZE} onPage={setListPage} noun="suppliers" />}
            </div>
          )}
        </div>
      </div>

      {openClient && <ClientDrawer clientId={openClient} onClose={() => { setOpenClient(null); loadClients(); if (tab === "suppliers") loadSuppliers(); }} onOpenAsset={() => {}} />}
      {newClient && <NewClientDrawer onClose={() => setNewClient(false)} onCreated={() => { setNewClient(false); loadClients(); }} />}
      {newSupplier && <NewSupplierDrawer onClose={() => setNewSupplier(false)} onCreated={() => { setNewSupplier(false); loadSuppliers(); }} />}
      {openSupplier && <SupplierDrawer supplier={openSupplier} onClose={() => setOpenSupplier(null)} onSaved={loadSuppliers} />}
      <BulkPrintDialog open={printDlg} onClose={() => { setPrintDlg(false); setPrintIds(null); }} ids={printIds ?? [...sel]} noun="client"
        endpoint="/documents/render-client-labels" idKey="client_ids"
        docTypes={["client_label", "label", "contact_card"]} />
      {mergePrev && <MergePreviewDialog preview={mergePrev} busy={bulkBusy} onCancel={() => setMergePrev(null)} onConfirm={confirmMerge} />}

      {ctxMenu && (
        <div ref={ctxRef} className="fixed z-[60]" style={{ top: ctxMenu.y, left: ctxMenu.x }}>
          <div className="bg-white border border-slate-200 rounded-xl shadow-drawer py-1.5 w-[220px] animate-menu-in">
            <div className="px-3 py-1 text-[11px] font-bold text-ink-tertiary uppercase tracking-wide">Actions</div>
            <button onClick={() => { setCtxMenu(null); setPrintIds(null); setPrintDlg(true); }} className="flex items-center gap-2 w-full text-left px-3 py-2 rounded-lg text-[13px] text-ink-primary hover:bg-slate-50 transition-colors"><M n="print" c="text-sm text-ink-tertiary" />Print labels</button>
            <button onClick={() => { setCtxMenu(null); bulkExport(); }} className="flex items-center gap-2 w-full text-left px-3 py-2 rounded-lg text-[13px] text-ink-primary hover:bg-slate-50 transition-colors"><M n="download" c="text-sm text-ink-tertiary" />Export CSV</button>
            {sel.size >= 2 && <button onClick={() => { setCtxMenu(null); bulkMerge(); }} className="flex items-center gap-2 w-full text-left px-3 py-2 rounded-lg text-[13px] text-ink-primary hover:bg-slate-50 transition-colors"><M n="merge" c="text-sm text-ink-tertiary" />Merge {sel.size} contacts</button>}
            <div className="border-t border-slate-100 my-1" />
            <button onClick={() => { setCtxMenu(null); bulkDelete(); }} className="flex items-center gap-2 w-full text-left px-3 py-2 rounded-lg text-[13px] text-rose-600 hover:bg-rose-50 transition-colors"><M n="delete" c="text-sm" />Delete {sel.size} contact{sel.size === 1 ? "" : "s"}</button>
            <div className="border-t border-slate-100 my-1" />
            <button onClick={() => { setCtxMenu(null); clearSel(); }} className="flex items-center gap-2 w-full text-left px-3 py-2 rounded-lg text-[13px] text-ink-tertiary hover:bg-slate-50 transition-colors"><M n="deselect" c="text-sm" />Deselect all</button>
          </div>
        </div>
      )}
    </Shell>
  );
}

/* ── Merge preview dialog — shows what a merge will move before it runs ───────── */
function MergePreviewDialog({ preview, busy, onCancel, onConfirm }: { preview: any; busy: boolean; onCancel: () => void; onConfirm: () => void }) {
  const p = preview;
  const moveRows = (Object.entries(p.moved as Record<string, number>) as [string, number][]).filter(([, n]) => n > 0);
  const totalMoved = moveRows.reduce((s, [, n]) => s + n, 0);
  const LABELS: Record<string, string> = { devices: "devices / assets", orders: "work orders", invoices: "invoices", payments: "payments", feedback: "feedback", ledger: "balance entries" };
  const FLD: Record<string, string> = { phone: "Phone", email: "Email", address: "Address", notes: "Notes", discount_card: "Discount card", source: "Lead source", manager_id: "Manager" };
  return (
    <div className="fixed inset-0 z-[60] flex items-center justify-center p-4">
      <div className="absolute inset-0 bg-ink-primary/40 backdrop-blur-[2px]" aria-hidden="true" onClick={busy ? undefined : onCancel} />
      <div className="relative bg-white rounded-2xl shadow-clay-drawer border border-slate-200 w-full max-w-md max-h-[85vh] overflow-y-auto">
        <div className="p-5 border-b border-slate-200 flex items-center gap-2">
          <span className="w-9 h-9 rounded-xl bg-amber-50 text-amber-600 grid place-items-center border border-amber-100"><M n="merge" c="text-base" /></span>
          <div><h3 className="text-sm font-bold text-ink-primary">Merge {p.sources.length} contact{p.sources.length === 1 ? "" : "s"}</h3>
            <p className="text-[11px] text-ink-tertiary">Everything below moves into <span className="font-bold text-ink-primary">{p.target.name}</span>.</p></div>
        </div>
        <div className="p-5 space-y-4 text-xs">
          <div>
            <div className="text-[11px] font-bold text-ink-tertiary mb-1.5">Merging in</div>
            {p.sources.map((s: any) => <div key={s.id} className="flex items-center justify-between py-0.5"><span className="font-semibold text-ink-primary">{s.name}</span><span className="text-ink-tertiary">→ removed</span></div>)}
          </div>
          <div>
            <div className="text-[11px] font-bold text-ink-tertiary mb-1.5">What moves {totalMoved ? `(${totalMoved})` : ""}</div>
            {moveRows.length === 0 ? <div className="text-ink-tertiary">No linked records — just the contact details.</div> :
              <div className="grid grid-cols-2 gap-1.5">{moveRows.map(([k, n]) => <div key={k} className="flex items-center gap-1.5"><span className="tabular-nums font-bold text-ink-primary">{n}</span><span className="text-ink-secondary">{LABELS[k] || k}</span></div>)}</div>}
          </div>
          {p.field_fills.length > 0 && (
            <div>
              <div className="text-[11px] font-bold text-ink-tertiary mb-1.5">Blank fields filled</div>
              {p.field_fills.map((f: any, i: number) => <div key={i} className="flex items-center justify-between py-0.5 gap-2"><span className="text-ink-secondary whitespace-nowrap">{FLD[f.field] || f.field}</span><span className="font-semibold text-ink-primary truncate" title={String(f.value)}>{String(f.value)}</span></div>)}
            </div>
          )}
          <div className="flex items-center justify-between pt-1 border-t border-slate-100">
            <span className="text-[11px] font-bold text-ink-tertiary">Combined balance</span>
            <span className={`tabular-nums font-bold ${(p.result_balance ?? 0) > 0 ? "text-rose-600" : "text-emerald-600"}`}>{Math.abs(p.result_balance ?? 0).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })} {(p.result_balance ?? 0) > 0 ? "(owes)" : "(credit)"}</span>
          </div>
          <div className="flex items-start gap-1.5 p-2.5 rounded-lg bg-slate-50 border border-slate-200 text-[11px] text-ink-secondary"><M n="history" c="text-sm mt-0.5" /><span>The source contacts are removed, but you can undo this right after if it's wrong.</span></div>
        </div>
        <div className="p-4 border-t border-slate-200 flex justify-end gap-2">
          <button onClick={onCancel} disabled={busy} className="px-4 py-2 rounded-xl text-xs font-bold text-ink-secondary bg-white border border-slate-200 hover:bg-slate-50 disabled:opacity-50">Cancel</button>
          <button onClick={onConfirm} disabled={busy} className="px-4 py-2 rounded-xl bg-primary text-white text-xs font-bold shadow-clay-sm hover:brightness-110 disabled:opacity-50">{busy ? "Merging…" : "Merge contacts"}</button>
        </div>
      </div>
    </div>
  );
}

/* ── New supplier drawer (create; POST /suppliers) ─────────────── */
function NewSupplierDrawer({ onClose, onCreated }: { onClose: () => void; onCreated: () => void }) {
  const [f, setF] = useState<any>({ name: "", contact_name: "", phone: "", email: "", lead_days: "" });
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const set = (k: string) => (e: any) => setF({ ...f, [k]: e.target.value });
  async function save() {
    if (!f.name.trim()) { setErr("Supplier name is required"); return; }
    setBusy(true); setErr(null);
    try {
      await api.post("/suppliers", {
        name: f.name.trim(), contact_name: f.contact_name || null, phone: f.phone || null,
        email: f.email || null, lead_days: f.lead_days ? Number(f.lead_days) : null,
      });
      onCreated();
    } catch (e: any) { setErr(e.message || "Could not create supplier"); setBusy(false); }
  }
  return (
    <div className="fixed inset-0 z-50 flex justify-end">
      <div className="absolute inset-0 bg-ink-primary/40 backdrop-blur-[2px]" aria-hidden="true" onClick={onClose} />
      <div className="relative w-[440px] max-w-full bg-white h-full shadow-drawer flex flex-col">
        <div className="flex items-center justify-between px-5 py-4 border-b border-slate-200">
          <h2 className="font-bold text-ink-primary">New supplier</h2>
          <button aria-label="Close" onClick={onClose} className="w-8 h-8 rounded-lg hover:bg-slate-200/60 flex items-center justify-center text-ink-tertiary"><M n="close" c="text-base" /></button>
        </div>
        <div className="flex-1 overflow-y-auto p-5 space-y-4">
          {err && <div className="rounded-lg bg-rose-50 border border-rose-200 text-rose-700 text-xs px-3 py-2">{err}</div>}
          {[["name", "Supplier name *"], ["contact_name", "Contact person"], ["phone", "Phone"], ["email", "Email"], ["lead_days", "Lead time (days)"]].map(([k, l]) => (
            <div key={k}>
              <label className="block text-[11px] font-semibold text-ink-tertiary mb-1">{l}</label>
              <input value={f[k]} onChange={set(k)} type={k === "lead_days" ? "number" : "text"} className="w-full bg-white border border-slate-200 rounded-lg text-sm px-3 py-2 focus:outline-none focus:ring-1 focus:ring-primary" />
            </div>
          ))}
        </div>
        <div className="px-5 py-4 border-t border-slate-200 flex justify-end gap-2">
          <button onClick={onClose} className="px-4 py-2 rounded-lg border border-slate-200 text-ink-secondary hover:bg-slate-100 font-semibold text-xs">Cancel</button>
          <button onClick={save} disabled={busy} className="px-4 py-2 rounded-lg bg-primary text-white font-semibold text-xs hover:bg-primary-container disabled:opacity-60">{busy ? "Saving…" : "Create supplier"}</button>
        </div>
      </div>
    </div>
  );
}
