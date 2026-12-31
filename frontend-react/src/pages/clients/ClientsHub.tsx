import { useMe, hasFeature } from "../../context/Me";
import { humanize } from "../../lib/humanize";
import { useEffect, useState } from "react";
import Shell, { M } from "../../components/Shell";
import EmptyState from "../../components/EmptyState";
import { api, downloadAuthed } from "../../api/client";
import { money } from "../orders/types";
import ClientDrawer from "../orders/ClientDrawer";
import Drawer from "../../components/Drawer";
import Dialog from "../../components/Dialog";
import NewClientDrawer from "../../components/NewClientDrawer";
import BulkPrintDialog from "../../components/BulkPrintDialog";
import { Supplier } from "../inventory/types";
import SupplierDrawer from "./SupplierDrawer";
import { useTerminology } from "../../lib/useTerminology";
import Pager from "../../components/Pager";
import DataTable, { useColumnPrefs, type ColumnDef } from "../../components/DataTable";
import SelectionMenu, { useSelectionMenu } from "../../components/SelectionMenu";
import { useDebounced, useServerPage } from "../../hooks/useServerPage";
import { alertDialog, confirmDialog } from "../../lib/dialog";
import TagFilterChip from "./TagFilterChip";
import { Avatar } from "../orders/look";
import { MoreMenu, btnGhost, btnPrimary } from "../invoices/billing";
import MembershipsView from "../memberships/MembershipsView";
import { hueText, tint } from "../../lib/tint";
import ImportDrawer from "../../components/ImportDrawer";
import { buttonClass } from "../../components/Button";
import { TableCount, useClientSort } from "../../components/Table";
import RecentlyDeletedDrawer from "./RecentlyDeletedDrawer";

type BulkDeleteOut = { deleted: string[]; skipped: { id: string; name?: string | null; reason: string; message?: string }[] };

const plural = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;
const andList = (xs: string[]) => xs.length < 2 ? xs.join("") : `${xs.slice(0, -1).join(", ")} and ${xs[xs.length - 1]}`;
// Why a contact can't be deleted: it has records the server won't orphan (see HAS_HISTORY).
const KEPT_WHY = "jobs, invoices or devices";

/* After a bulk delete, in plain sentences: "2 contacts deleted. Vikram Reddy was kept because they
   have jobs, invoices or devices. To remove them, merge them into another contact." */
export function bulkDeleteReport(r: BulkDeleteOut): string {
  const kept = r.skipped || [];
  const history = kept.filter((s) => s.reason === "history");
  const other = kept.length - history.length;
  const out = [r.deleted.length ? `${plural(r.deleted.length, "contact")} deleted.` : "No contacts were deleted."];
  if (history.length) {
    const names = history.map((s) => (s.name || "").trim()).filter(Boolean);
    const unnamed = history.length - names.length;
    if (!names.length) {
      out.push(history.length === 1
        ? `1 contact was kept because it has ${KEPT_WHY}. To remove it, merge it into another contact.`
        : `${history.length} contacts were kept because they have ${KEPT_WHY}. To remove them, merge them into another contact.`);
    } else {
      const who = andList(unnamed ? [...names, plural(unnamed, "other contact")] : names);
      out.push(`${who} ${history.length === 1 ? "was" : "were"} kept because they have ${KEPT_WHY}. To remove them, merge them into another contact.`);
    }
  }
  if (other) out.push(`${other} couldn't be deleted (already gone or not yours).`);
  return out.join(" ");
}
export const bulkDeleteTitle = (n: number) => `Delete ${plural(n, "contact")}?`;
export const BULK_DELETE_BODY = `You can restore them from Recently deleted for 30 days. Contacts with ${KEPT_WHY} are kept.`;
export const deleteOneTitle = (name?: string) => `Delete ${name || "this contact"}?`;
export const deleteOneBody = (_name?: string) => "You can restore it from Recently deleted for 30 days.";
/* The line on the delete success message (P2-15): what went, with Undo next to it. */
/* The restored message; a link to a row deleted since (payer, price list) is named, not hidden. */
export function restoredText(name: string, dropped: string[] = []): string {
  const base = `Restored ${name || "the contact"}.`;
  if (!dropped.length) return base;
  const list = dropped.join(", ");
  return `${base} ${list.charAt(0).toUpperCase()}${list.slice(1)} (deleted since).`;
}
export function deletedText(names: string[]): string {
  if (names.length === 1) return `Deleted ${names[0] || "1 contact"}.`;
  return `Deleted ${plural(names.length, "contact")}.`;
}

type Client = { id: string; name?: string; phone?: string; email?: string; loyalty_tier?: string; balance?: number; devices?: any[]; order_count?: number };
type Tab = "clients" | "memberships" | "suppliers";
const TAB_LABEL: Record<Tab, string> = { clients: "Contacts", memberships: "Memberships", suppliers: "Suppliers" };

/* Tier is an exception worth seeing (VIP, gold, silver), so it only shows when a client has
   one; "standard" or no tier reads as a quiet dash. */
const TIER_HUE: Record<string, string> = { vip: "#0059ba", gold: "#BA7517", silver: "#64748b" };
export function TierPill({ tier }: { tier?: string | null }) {
  const k = (tier || "").trim().toLowerCase();
  if (!k || k === "standard") return <span className="text-ink-tertiary">—</span>;
  const hue = TIER_HUE[k] || "#378ADD";
  return <span className="inline-flex items-center px-2 py-0.5 rounded-full text-xs font-semibold whitespace-nowrap" style={{ background: tint(hue), color: hueText(hue) }}>{k === "vip" ? "VIP" : humanize(tier)}</span>;
}

export default function ClientsHub() {
  const term = useTerminology();
  const { can, me } = useMe();
  const tabs: Tab[] = hasFeature(me, "inventory") ? ["clients", "memberships", "suppliers"] : ["clients", "memberships"];   // suppliers: Shop plan
  const [tab, setTab] = useState<Tab>(() => (new URLSearchParams(window.location.search).get("tab") === "memberships" ? "memberships" : "clients"));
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
  // P2-14/15: the last delete, so its success message can offer Undo (a restore of each one)
  const [deleted, setDeleted] = useState<{ ids: string[]; names: string[] } | null>(null);
  const [restored, setRestored] = useState<string | null>(null);
  const [showDeleted, setShowDeleted] = useState(false);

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
  // The server search also finds a phone typed in another format ("+1 646 555 0101" vs
  // "(646) 555-0101") and name words in any order; its hits are kept alongside the local filter.
  const [sHits, setSHits] = useState<Set<string> | null>(null);
  useEffect(() => {
    if (tab !== "suppliers" || !dq) { setSHits(null); return; }
    let live = true;
    api.get<{ items: Supplier[] }>(`/suppliers?search=${encodeURIComponent(dq)}`)
      .then((r) => { if (live) setSHits(new Set((r.items || []).map((s) => s.id))); })
      .catch(() => { if (live) setSHits(null); });
    return () => { live = false; };
  }, [tab, dq]);
  const sRows = (suppliers ?? []).filter((s) => !q || !!sHits?.has(s.id) || [s.name, s.contact_name, s.phone, s.email].some((v) => (v || "").toLowerCase().includes(q.toLowerCase())));
  // Numbered pagination — one shared page (Clients and Suppliers tabs never show at once).
  const PAGE_SIZE = 50;
  const [listPage, setListPage] = useState(1);
  useEffect(() => { setListPage(1); }, [tab, q]);
  const pageC = cRows;
  const sPages = Math.max(1, Math.ceil(sRows.length / PAGE_SIZE));

  const allSel = cRows.length > 0 && cRows.every((c) => sel.has(c.id));
  function toggle(id: string) { const n = new Set(sel); n.has(id) ? n.delete(id) : n.add(id); setSel(n); }
  function toggleAll() { const n = new Set(sel); cRows.forEach((c) => (allSel ? n.delete(c.id) : n.add(c.id))); setSel(n); }
  const rowMenu = useSelectionMenu();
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

  // F18: one server action. It deletes what it can and says what it kept and why (a contact
  // with history is merged, not deleted), instead of a DELETE per contact that stopped halfway.
  async function bulkDelete() {
    if (!(await confirmDialog(BULK_DELETE_BODY, { title: bulkDeleteTitle(sel.size), danger: true, confirmLabel: "Delete" }))) return;
    setBulkBusy(true);
    try {
      const r = await api.post<BulkDeleteOut>("/clients/bulk-delete", { ids: [...sel] });
      const names = Object.fromEntries(cRows.map((c) => [c.id, c.name || ""]));
      if (r.deleted?.length) { setRestored(null); setMerged(null); setDeleted({ ids: r.deleted, names: r.deleted.map((id) => names[id] || "") }); }
      clearSel(); loadClients();
      if (r.skipped?.length) await alertDialog(bulkDeleteReport(r), "Some contacts were kept");
    }
    catch (e: any) { setErr(e.message || "Bulk delete failed"); }
    finally { setBulkBusy(false); }
  }
  async function deleteOne(c: Client) {
    if (!(await confirmDialog(deleteOneBody(c.name), { title: deleteOneTitle(c.name), danger: true, confirmLabel: "Delete" }))) return;
    try {
      await api.del(`/clients/${c.id}`); const n = new Set(sel); n.delete(c.id); setSel(n); loadClients();
      setRestored(null); setMerged(null); setDeleted({ ids: [c.id], names: [c.name || ""] });
    }
    catch (e: any) { setErr(e.message || "Delete failed"); }
  }
  async function undoDelete() {
    if (!deleted) return;
    setBulkBusy(true);
    try {
      const left = { ids: [...deleted.ids], names: [...deleted.names] };
      try {
        while (left.ids.length) {
          const r = await api.post<{ links_not_restored?: string[] }>(`/clients/recently-deleted/${left.ids[0]}/restore`, {});
          if (r?.links_not_restored?.length) setRestored(restoredText(left.names[0], r.links_not_restored));
          left.ids.shift(); left.names.shift();   // a retry after a failure skips the ones already back
        }
      } finally { setDeleted(left.ids.length ? left : null); }
      loadClients();
    }
    catch (e: any) { setErr(e.message || "Undo failed"); loadClients(); }
    finally { setBulkBusy(false); }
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
      setDeleted(null); setMerged({ logId: res.merge_log_id, targetName: mergePrev.target.name, count: mergePrev.sources.length });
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
  // F18: built on the server, which checks the export right and contact scope, logs it and tells the owner.
  async function bulkExport() {
    setBulkBusy(true);
    try { await downloadAuthed("/clients/export/csv", { ids: [...sel] }); }
    catch (e: any) { setErr(e.message || "Couldn't export the selected contacts. Try again."); }
    finally { setBulkBusy(false); }
  }
  const canExport = can("can_export_clients"), canDelete = can("can_delete_clients");
  // Supplier money (what we owe) is visible with the purchase-price OR the finance right.
  const canSupplierMoney = can("can_view_purchase_price") || can("can_view_finance");

  const clientColDefs: ColumnDef<Client>[] = [
    { key: "sel", label: <input type="checkbox" aria-label="Select all" checked={allSel} onChange={toggleAll} />, width: 40, resizable: false, draggable: false,
      render: (c) => <span onClick={(e) => e.stopPropagation()}><input type="checkbox" aria-label="Select row" checked={sel.has(c.id)} onChange={() => toggle(c.id)} /></span> },
    { key: "name", label: "Contact", sortField: "name", width: 200, render: (c) => <span className="flex items-center gap-2.5 min-w-0"><Avatar name={/\p{L}/u.test(c.name || "") ? c.name : null} size={26} /><span className="font-semibold text-ink-primary truncate">{c.name || "—"}</span></span> },
    { key: "phone", label: "Phone", width: 130, render: (c) => <span className="tabular-nums whitespace-nowrap">{c.phone || "—"}</span> },
    { key: "email", label: "Email", width: 180, render: (c) => <span className="block truncate text-ink-tertiary" title={c.email || undefined}>{c.email || "—"}</span> },
    { key: "tier", label: "Tier", width: 90, render: (c) => <TierPill tier={c.loyalty_tier} /> },
    { key: "balance", label: "Balance", sortField: "balance", num: true, width: 110, render: (c) => <span className="font-semibold text-ink-primary">{c.balance == null ? "—" : money(c.balance)}</span> },
    { key: "assets", label: term.assets, num: true, width: 90, render: (c) => <span className="font-semibold text-ink-primary">{c.devices?.length ?? 0}</span> },
    { key: "orders", label: "Orders", sortField: "order_count", num: true, width: 90, render: (c) => <span className="font-semibold text-ink-primary">{c.order_count ?? 0}</span> },
    { key: "actions", label: <span className="sr-only">Actions</span>, width: 56, resizable: false, draggable: false, render: (c) => <span onClick={(e) => e.stopPropagation()}><MoreMenu label={`More actions for ${c.name || "contact"}`} items={[
      { label: "Open", icon: "open_in_new", onClick: () => setOpenClient(c.id) },
      { label: "Print label", icon: "print", onClick: () => { setPrintIds([c.id]); setPrintDlg(true); } },
      ...(canDelete ? [{ label: "Delete", icon: "delete", danger: true, onClick: () => deleteOne(c) }] : []),
    ]} /></span> },
  ];
  const cSort = useClientSort<Client>({ field: "name", dir: "asc" });
  const cColPrefs = useColumnPrefs("clients-list", clientColDefs);

  const supplierColDefs: ColumnDef<Supplier>[] = [
    { key: "name", label: "Supplier", sortField: "name", width: 200, render: (s) => <span className="font-semibold text-ink-primary">{s.name || "—"}</span> },
    { key: "contact", label: "Contact", width: 150, render: (s) => s.contact_name || "—" },
    { key: "phone", label: "Phone", width: 130, render: (s) => <span className="tabular-nums">{s.phone || "—"}</span> },
    { key: "email", label: "Email", width: 180, render: (s) => <span className="block truncate text-ink-tertiary" title={s.email || undefined}>{s.email || "—"}</span> },
    { key: "lead_days", label: "Lead days", sortField: "lead_days", num: true, width: 100, render: (s) => s.lead_days ?? "—" },
    // Balance here is supplier money — only for a viewer with the purchase-price or finance right.
    ...(canSupplierMoney ? [{ key: "balance", label: "Balance", sortField: "balance", num: true, width: 110, render: (s: Supplier) => <span className="font-semibold text-ink-primary">{s.balance == null ? "—" : money(s.balance)}</span> } as ColumnDef<Supplier>] : []),
  ];
  const sSort = useClientSort<Supplier>({ field: "name", dir: "asc" });
  const sColPrefs = useColumnPrefs("suppliers-list", supplierColDefs);
  const pageS = sSort.sorted(sRows, (row, field) => row[field as keyof Supplier])
    .slice((Math.min(listPage, sPages) - 1) * PAGE_SIZE, Math.min(listPage, sPages) * PAGE_SIZE);

  const errNote = <div role="alert" className="flex items-start gap-1.5 rounded-lg bg-rose-50 border border-rose-200 text-rose-700 text-xs px-3 py-2"><M n="error" c="text-sm mt-px" /><span>{err}</span></div>;

  return (
    <Shell title="Contacts">
      {importing && <ImportDrawer kind={importing} onClose={() => setImporting(null)} onDone={() => { if (importing === "clients") loadClients(); else loadSuppliers(); }} />}
      <div className="flex-1 overflow-y-auto">
        <div className="px-6 pt-4 flex items-center gap-1 border-b border-slate-200/70">
          {tabs.map((t) => (
            <button key={t} onClick={() => { setTab(t); clearSel(); }}
              className={`px-3 py-2 text-sm font-semibold rounded-t-lg -mb-px border-b-2 capitalize ${tab === t ? "text-primary border-primary" : "text-ink-tertiary border-transparent hover:text-ink-primary"}`}>
              {TAB_LABEL[t]}
            </button>
          ))}
        </div>

        <div className="p-6 space-y-4">
          <div className="bg-white rounded-2xl border border-slate-200/90 shadow-clay-sm p-3.5 flex flex-wrap items-center justify-between gap-3">
            {tab === "clients"
              ? <div className="flex items-center gap-2">
                  {can("can_create_clients") && <button aria-label="New contact" onClick={() => setNewClient(true)} className={`${btnPrimary} min-w-[8.5rem] justify-center`}><M n="add" c="text-sm" />Contact</button>}
                  {can("can_create_clients") && <button onClick={() => setImporting("clients")} className={`${btnGhost} bg-white`}><M n="upload" c="text-sm" />Import</button>}
                </div>
              : tab === "suppliers" ? <div className="flex items-center gap-2">
                  <button aria-label="New supplier" onClick={() => setNewSupplier(true)} className={`${btnPrimary} min-w-[8.5rem] justify-center`}><M n="add" c="text-sm" />Supplier</button>
                  {can("can_manage_inventory") && <button onClick={() => setImporting("suppliers")} className={`${btnGhost} bg-white`}><M n="upload" c="text-sm" />Import</button>}
                </div>
              : <a href="/catalog?tab=plans" className={`${btnGhost} bg-white`}><M n="workspace_premium" c="text-sm" />Manage plans</a>}
            <div className="flex flex-wrap items-center gap-2 w-full sm:w-auto">
              {tab === "clients" && canDelete && <button onClick={() => setShowDeleted(true)} className={`${btnGhost} bg-white`} title="Contacts deleted in the last 30 days"><M n="history" c="text-sm" />Recently deleted</button>}
              {tab === "clients" && <TagFilterChip value={tagId} onChange={(id) => { setTagId(id); clearSel(); }} />}
              <div className="relative w-full sm:w-72"><M n="search" c="absolute left-2.5 top-1/2 -translate-y-1/2 text-ink-tertiary text-sm pointer-events-none" /><input value={q} onChange={(e) => setQ(e.target.value)} aria-label="Search contacts" className="glass-input h-9 w-full rounded-xl pl-8 pr-3 text-sm text-ink-primary" placeholder="Search name, phone or email…" /></div>
            </div>
          </div>

          {tab === "memberships" && <MembershipsView q={dq} />}

          {tab === "clients" && merged && (
            <div className="bg-emerald-50 rounded-2xl border border-emerald-200 shadow-clay-sm px-4 py-2.5 flex items-center gap-2 text-xs font-semibold">
              <M n="check_circle" c="text-sm text-emerald-600" />
              <span className="text-emerald-800">Merged {merged.count} contact{merged.count === 1 ? "" : "s"} into {merged.targetName}.</span>
              <div className="flex-1" />
              <button onClick={undoMerge} disabled={bulkBusy} className="hit44 px-3 py-1.5 rounded-lg bg-white border border-emerald-300 text-emerald-700 hover:bg-emerald-50 disabled:opacity-50 flex items-center gap-1"><M n="history" c="text-sm" />Undo</button>
              <button aria-label="Close" onClick={() => setMerged(null)} className="px-2 py-1.5 rounded-lg hover:bg-emerald-100 text-emerald-700"><M n="close" c="text-sm" /></button>
            </div>
          )}

          {tab === "clients" && deleted && (
            <div role="status" data-testid="deleted-banner" className="bg-emerald-50 rounded-2xl border border-emerald-200 shadow-clay-sm px-4 py-2.5 flex items-center gap-2 text-xs font-semibold">
              <M n="check_circle" c="text-sm text-emerald-600" />
              <span className="text-emerald-800">{deletedText(deleted.names)} You can restore {deleted.ids.length === 1 ? "it" : "them"} for 30 days.</span>
              <div className="flex-1" />
              <button onClick={undoDelete} disabled={bulkBusy} className="hit44 px-3 py-1.5 rounded-lg bg-white border border-emerald-300 text-emerald-700 hover:bg-emerald-50 disabled:opacity-50 flex items-center gap-1"><M n="history" c="text-sm" />Undo</button>
              <button aria-label="Close" onClick={() => setDeleted(null)} className="px-2 py-1.5 rounded-lg hover:bg-emerald-100 text-emerald-700"><M n="close" c="text-sm" /></button>
            </div>
          )}
          {tab === "clients" && restored && (
            <div role="status" className="bg-emerald-50 rounded-2xl border border-emerald-200 shadow-clay-sm px-4 py-2.5 flex items-center gap-2 text-xs font-semibold">
              <M n="check_circle" c="text-sm text-emerald-600" />
              <span className="text-emerald-800">{restored}</span>
              <div className="flex-1" />
              <button aria-label="Close" onClick={() => setRestored(null)} className="px-2 py-1.5 rounded-lg hover:bg-emerald-100 text-emerald-700"><M n="close" c="text-sm" /></button>
            </div>
          )}

          {tab === "clients" && <SelectionMenu menu={rowMenu} count={sel.size} onClear={clearSel} items={[
            { label: "Print", icon: "print", onClick: () => { setPrintIds(null); setPrintDlg(true); } },
            ...(canExport ? [{ label: "Export", icon: "download", onClick: bulkExport }] : []),
            ...(canDelete && sel.size > 1 ? [{ label: "Merge", icon: "merge", onClick: bulkMerge }] : []),
            ...(canDelete ? [{ label: "Delete", icon: "delete", onClick: bulkDelete, danger: true }] : []),
          ]} />}

          {tab === "clients" && (
            <div className="bg-white rounded-2xl border border-slate-200/90 shadow-clay-sm overflow-hidden">
              {err && rows && <div className="px-4 py-3">{errNote}</div>}
              <DataTable<Client>
                columns={cColPrefs.columns}
                columnWidths={cColPrefs.columnWidths}
                onResize={cColPrefs.onResize}
                onReorder={cColPrefs.onReorder}
                allColumns={cColPrefs.allColumns}
                hidden={cColPrefs.hidden}
                onToggleColumn={cColPrefs.toggleColumn}
                rows={cSort.sorted(pageC, (row, field) => row[field as keyof Client])}
                rowKey={(c) => c.id}
                sort={cSort.sort}
                onSort={cSort.onSort}
                loading={!rows}
                error={err && !rows ? <div className="px-4 py-3">{errNote}</div> : undefined}
                onRowClick={(c) => setOpenClient(c.id)}
                selection={{ count: sel.size, onClear: clearSel, label: "Selected contacts", actions: <>
                  <button onClick={() => { setPrintIds(null); setPrintDlg(true); }} disabled={bulkBusy} className={buttonClass("secondary", "sm")}><M n="print" c="text-sm" />Print</button>
                  {canExport && <button onClick={bulkExport} disabled={bulkBusy} className={buttonClass("secondary", "sm")}><M n="download" c="text-sm" />Export</button>}
                  {canDelete && <button onClick={bulkMerge} disabled={bulkBusy || sel.size < 2} className={buttonClass("secondary", "sm")}><M n="merge" c="text-sm" />Merge</button>}
                  {canDelete && <button onClick={bulkDelete} disabled={bulkBusy} className={buttonClass("danger", "sm")}><M n="delete" c="text-sm" />Delete</button>}
                </> }}
                onRowContextMenu={(c, e) => { if (sel.has(c.id) && !bulkBusy) rowMenu.openAt(e); }}
                rowClassName={(c) => sel.has(c.id) ? "bg-primary/5" : ""}
                emptyState={err ? undefined : <div className="py-10 px-4 text-center">
                  {tagId || dq ? <p className="text-ink-tertiary">{tagId ? "No contacts with this tag." : "No contacts found."}</p> : (
                    <div className="space-y-3">
                      <p className="text-ink-secondary">No contacts yet. Add one or import a CSV to start.</p>
                      {can("can_create_clients") && <button aria-label="New contact" onClick={() => setNewClient(true)} className={`${btnPrimary} min-w-[8.5rem] justify-center`}><M n="add" c="text-sm" />Contact</button>}
                    </div>
                  )}
                </div>}
              />
              {rows && <TableCount total={cp.total} noun="contacts" />}
              {rows && cRows.length > 0 && <Pager total={cp.total} page={cp.page} pageSize={cp.pageSize} onPage={cp.setPage} noun="contacts" />}
            </div>
          )}

          {tab === "suppliers" && (
            <div className="bg-white rounded-2xl border border-slate-200/90 shadow-clay-sm overflow-hidden">
              <DataTable<Supplier>
                columns={sColPrefs.columns}
                columnWidths={sColPrefs.columnWidths}
                onResize={sColPrefs.onResize}
                onReorder={sColPrefs.onReorder}
                allColumns={sColPrefs.allColumns}
                hidden={sColPrefs.hidden}
                onToggleColumn={sColPrefs.toggleColumn}
                rows={pageS}
                rowKey={(s) => s.id}
                sort={sSort.sort}
                onSort={sSort.onSort}
                loading={!suppliers}
                onRowClick={(s) => s.client_id ? setOpenClient(s.client_id) : setOpenSupplier(s)}
                emptyState={<EmptyState icon={<M n="local_shipping" c="text-lg" />} title={q ? "No suppliers found." : "No suppliers yet."}
                  action={q ? undefined : <button aria-label="New supplier" onClick={() => setNewSupplier(true)} className={`${btnPrimary} min-w-[8.5rem] justify-center`}><M n="add" c="text-sm" />Supplier</button>} />}
              />
              {suppliers && <TableCount total={sRows.length} noun="suppliers" />}
              {suppliers && sRows.length > 0 && <Pager total={sRows.length} page={Math.min(listPage, sPages)} pageSize={PAGE_SIZE} onPage={setListPage} noun="suppliers" />}
            </div>
          )}
        </div>
      </div>

      {openClient && <ClientDrawer clientId={openClient} onClose={() => { setOpenClient(null); loadClients(); if (tab === "suppliers") loadSuppliers(); }} onOpenAsset={() => {}} />}
      {newClient && <NewClientDrawer noun="contact" onClose={() => setNewClient(false)} onCreated={() => { setNewClient(false); loadClients(); }} />}
      {newSupplier && <NewSupplierDrawer onClose={() => setNewSupplier(false)} onCreated={() => { setNewSupplier(false); loadSuppliers(); }} />}
      {openSupplier && <SupplierDrawer supplier={openSupplier} onClose={() => setOpenSupplier(null)} onSaved={loadSuppliers} />}
      <BulkPrintDialog open={printDlg} onClose={() => { setPrintDlg(false); setPrintIds(null); }} ids={printIds ?? [...sel]} noun="contact"
        endpoint="/documents/render-client-labels" idKey="client_ids"
        docTypes={["client_label", "label", "contact_card"]} />
      {showDeleted && canDelete && <RecentlyDeletedDrawer canRestore={canDelete} onClose={() => setShowDeleted(false)}
        onRestored={(name, dropped) => { setDeleted(null); setRestored(restoredText(name, dropped)); loadClients(); }} />}
      {mergePrev && <MergePreviewDialog preview={mergePrev} busy={bulkBusy} onCancel={() => setMergePrev(null)} onConfirm={confirmMerge} />}
    </Shell>
  );
}

/* Combined balance after a merge: what they owe, their credit, or nothing at all. A null total means
 * a supplier balance was withheld from this viewer, so it can't be summed — show a neutral dash. */
export function balanceText(b?: number | null): string {
  if (b == null) return "—";
  const v = Math.round(b * 100) / 100;
  if (v > 0) return `${money(v)} owed`;
  if (v < 0) return `${money(-v)} credit`;
  return "Nothing owed";
}
const balanceTone = (b?: number | null) => ((b ?? 0) > 0.004 ? "text-rose-600" : (b ?? 0) < -0.004 ? "text-emerald-600" : "text-ink-secondary");

/* ── Merge preview dialog — shows what a merge will move before it runs ───────── */
function MergePreviewDialog({ preview, busy, onCancel, onConfirm }: { preview: any; busy: boolean; onCancel: () => void; onConfirm: () => void }) {
  const p = preview;
  const moveRows = (Object.entries(p.moved as Record<string, number>) as [string, number][]).filter(([, n]) => n > 0);
  const totalMoved = moveRows.reduce((s, [, n]) => s + n, 0);
  const LABELS: Record<string, string> = { devices: "devices / assets", orders: "work orders", invoices: "invoices", payments: "payments", feedback: "feedback", ledger: "balance entries" };
  const FLD: Record<string, string> = { phone: "Phone", email: "Email", address: "Address", notes: "Notes", discount_card: "Discount card", source: "Lead source", campaign: "Campaign", medium: "Medium", manager_id: "Manager" };
  return (
    <Dialog size="sm" title={`Merge ${p.sources.length} contact${p.sources.length === 1 ? "" : "s"}`} onClose={busy ? () => {} : onCancel}
      sub={<>Everything below moves into <span className="font-semibold text-ink-primary">{p.target.name}</span>.</>}
      footer={<>
        <button onClick={onConfirm} disabled={busy} className={buttonClass("primary", "md")}>{busy ? "Merging…" : "Merge contacts"}</button>
        <button onClick={onCancel} disabled={busy} className={buttonClass("secondary", "md")}>Cancel</button>
      </>}>
        <div className="space-y-4 text-xs">
          <div>
            <div className="text-xs font-semibold text-ink-tertiary mb-1.5">Merging in</div>
            {p.sources.map((s: any) => <div key={s.id} className="flex items-center justify-between py-0.5"><span className="font-semibold text-ink-primary">{s.name}</span><span className="text-ink-tertiary">→ removed</span></div>)}
          </div>
          <div>
            <div className="text-xs font-semibold text-ink-tertiary mb-1.5">What moves {totalMoved ? `(${totalMoved})` : ""}</div>
            {moveRows.length === 0 ? <div className="text-ink-tertiary">No linked records — just the contact details.</div> :
              <div className="grid grid-cols-2 gap-1.5">{moveRows.map(([k, n]) => <div key={k} className="flex items-center gap-1.5"><span className="tabular-nums font-semibold text-ink-primary">{n}</span><span className="text-ink-secondary">{LABELS[k] || k}</span></div>)}</div>}
          </div>
          {p.field_fills.length > 0 && (
            <div>
              <div className="text-xs font-semibold text-ink-tertiary mb-1.5">Blank fields filled</div>
              {p.field_fills.map((f: any, i: number) => <div key={i} className="flex items-center justify-between py-0.5 gap-2"><span className="text-ink-secondary whitespace-nowrap">{FLD[f.field] || f.field}</span><span className="font-semibold text-ink-primary truncate" title={String(f.value)}>{String(f.value)}</span></div>)}
            </div>
          )}
          <div className="flex items-center justify-between pt-1 border-t border-slate-100">
            <span className="text-xs font-semibold text-ink-tertiary">Combined balance</span>
            <span className={`tabular-nums font-semibold ${balanceTone(p.result_balance)}`}>{balanceText(p.result_balance)}</span>
          </div>
          <div className="flex items-start gap-1.5 p-2.5 rounded-lg bg-slate-50 border border-slate-200 text-xs text-ink-secondary"><M n="history" c="text-sm mt-0.5" /><span>The source contacts are removed, but you can undo this right after if it's wrong.</span></div>
        </div>
    </Dialog>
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
    <Drawer size="sm" title="New supplier" label="New supplier" onClose={onClose}
      footer={<>
        <button onClick={save} disabled={busy} className={buttonClass("primary", "md")}>{busy ? "Saving…" : "Create supplier"}</button>
        <button onClick={onClose} className={buttonClass("secondary", "md")}>Cancel</button>
      </>}>
          {err && <div className="rounded-lg bg-rose-50 border border-rose-200 text-rose-700 text-xs px-3 py-2">{err}</div>}
          {[["name", "Supplier name *"], ["contact_name", "Contact person"], ["phone", "Phone"], ["email", "Email"], ["lead_days", "Lead time (days)"]].map(([k, l]) => (
            <div key={k}>
              <label className="block text-xs font-semibold text-ink-tertiary mb-1">{l}</label>
              <input value={f[k]} onChange={set(k)} type={k === "lead_days" ? "number" : "text"} className="w-full bg-white border border-slate-200 rounded-xl text-sm px-3 h-9 focus:outline-none focus:ring-1 focus:ring-primary" />
            </div>
          ))}
    </Drawer>
  );
}
