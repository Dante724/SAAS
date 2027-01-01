import { NO_CUSTOMER } from "../../lib/noCustomer";
import { askCancelReason, droppedStatus } from "../../lib/cancelReason";
import DataTable, { useColumnPrefs, type ColumnDef } from "../../components/DataTable";
import { useClientSort } from "../../components/Table";
import TeklySelect from "../../components/TeklySelect";
import { controlClass } from "../../components/ControlButton";
import ViewSwitch from "../../components/ViewSwitch";
import Drawer from "../../components/Drawer";
import { fmtDay } from "../../lib/serverTime";
import QuickFilters, { asQuick, type Quick, type QuickCounts } from "./QuickFilters";
import { useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";
import LinkFilter from "../../components/LinkFilter";
import { ORDER_LINK_KEYS, orderLink } from "../../lib/linkFilters";
import Shell, { M } from "../../components/Shell";
import EmptyState from "../../components/EmptyState";
import { api } from "../../api/client";
import { alertDialog, promptDialog } from "../../lib/dialog";
import { Order, deviceName, money } from "./types";
import WODrawer from "./WODrawer";
import { Avatar, dueText, statusPill as pill } from "./look";
import { useMoves } from "../../lib/moves";
import BoardView from "./BoardView";
import SchedulerView from "./SchedulerView";
import { printReceipts } from "./printReceipts";
import { JobLabelsButton } from "./JobLabels";
import CreateOrderDrawer from "./CreateOrderDrawer";
import Pager from "../../components/Pager";
import { autoPrintIfClosed } from "../../lib/autoPrint";
import { Gate, useMe } from "../../context/Me";
import { useAssets } from "../../hooks/useAssets";
import FloatingMenu from "../../components/FloatingMenu";
import { loadFailed, showNotice } from "../../lib/notice";
import { Badge } from "../../components/Card";
import BulkPreview, { type BulkRequest, type BulkRunResult } from "./BulkPreview";
import UndoBar, { type UndoRun } from "./UndoBar";
import { PartArrivedTag, usePartArrivedFlags } from "./PartArrived";

type Status = { id: string; name?: string; key?: string; status_group?: string; color?: string; wip_limit?: number | null };
type SavedView = { id: string; name: string; params: any; is_shared?: boolean; mine?: boolean };
type Facets = { status_counts: Record<string, number>; assignees: { id: string; name: string }[]; open_jobs: number };
type BoardCard = { id: string; order_number?: string; status?: string; priority?: number; total?: number; client_id?: string | null; client_name?: string | null; device?: string | null; assigned_to_id?: string | null; assigned_to_name?: string | null; scheduled_for?: string | null; device_image_url?: string | null; status_age_hours?: number; parts_blocked?: boolean; type_id?: string };
// Board cards are a slimmer shape than list rows; map them onto Order so one card renderer serves both.
const cardToOrder = (c: BoardCard): Order => ({
  id: c.id, order_number: c.order_number, status: c.status, priority: c.priority, total: c.total, is_estimate: false,
  client: c.client_name ? { id: c.client_id || undefined, name: c.client_name } : null,
  device: c.device ? { brand: c.device } : null,
  assigned_to: c.assigned_to_name ? { name: c.assigned_to_name } : null,
  scheduled_for: c.scheduled_for,
  device_image_url: c.device_image_url, status_age_hours: c.status_age_hours, parts_blocked: c.parts_blocked, type_id: c.type_id,
});
const WO_PAGE_SIZE = 50;

// Columns a saved view from before the Priority and Due columns could name.
const OLD_COLS = ["order_id", "client", "device", "status", "assignee", "scheduled", "estimate"];

export default function WorkOrdersHub() {
  const [orders, setOrders] = useState<Order[] | null>(null);   // the current table page, or the board's cards
  const [total, setTotal] = useState(0);                         // rows matching the filters (server count)
  const [facets, setFacets] = useState<Facets | null>(null);
  const [boardCounts, setBoardCounts] = useState<Record<string, number>>({});
  const [tick, setTick] = useState(0);
  const [flags, setFlags] = useState<Record<string, { stalled: boolean; predicted_ready_at: string | null; over_by_min: number | null }>>({});
  const [err, setErr] = useState<string | null>(null);
  const [open, setOpen] = useState<Order | null>(null);
  const [create, setCreate] = useState<null | "order" | "estimate">(null);
  const [statuses, setStatuses] = useState<Status[]>([]);
  const [estStatuses, setEstStatuses] = useState<Status[]>([]);
  const [filter, setFilter] = useState<string | null>(null);   // status key
  // Multi-facet filter panel — sent to the server with status + text, so paging stays exact.
  // One open toolbar menu at a time (FloatingMenu: closes on outside click or Escape).
  type Menu = "filter" | "views" | "bulk-status" | "bulk-assign" | "bulk-priority" | "bulk-more" | "row";
  const [menu, setMenu] = useState<null | Menu>(null);
  const toggleMenu = (m: Menu) => { setRowAt(null); setMenu((cur) => (cur === m ? null : m)); };
  const closeMenu = () => { setMenu(null); setRowAt(null); };
  // Right-click on a selected row opens the bulk actions at the pointer; their menus then open there too.
  const [rowAt, setRowAt] = useState<{ x: number; y: number } | null>(null);
  const bulkAnchor = (m: Menu) => `[data-wo-menu="${rowAt ? "row" : m}"]`;
  const toolBtn = controlClass("plain", false, "max-sm:h-11");
  const [fAssignee, setFAssignee] = useState("");              // "" any · "__none" unassigned · else employee id
  const [fPriority, setFPriority] = useState("");              // "" any · "0"|"1"|"2" · "urgent" = 1 or 2
  const [quick, setQuick] = useState<Quick | "">("");            // one of the four numbers above the list
  const [counts, setCounts] = useState<QuickCounts | null>(null);
  useEffect(() => { if (quick === "owed" && counts && counts.owed == null) setQuick(""); }, [quick, counts]);   // a saved view from before the right was taken away
  const [fScheduled, setFScheduled] = useState<"" | "yes" | "no">("");
  const [fCustomer, setFCustomer] = useState<"" | "__none">("");   // "__none": jobs with no customer yet
  const [sel, setSel] = useState<Set<string>>(new Set());
  // Archive and restore need both delete permissions (same rule as the server's bulk archive).
  const { can } = useMe();
  const assets = useAssets();
  const canArchive = can("can_delete_orders") && can("can_delete_tickets");
  const [q, setQ] = useState("");
  const [dq, setDq] = useState("");   // debounced search text sent to the server
  useEffect(() => { const t = setTimeout(() => setDq(q.trim()), 300); return () => clearTimeout(t); }, [q]);
  const [view, setView] = useState<"table" | "board" | "scheduler">("table");
  const [woPage, setWoPage] = useState(1);   // table-view pagination
  const [createPrefill, setCreatePrefill] = useState<{ assigneeId?: string; scheduledFor?: string } | null>(null);
  const [views, setViews] = useState<SavedView[]>([]);
  function loadViews() { api.get<{ items: SavedView[] }>("/orders/filters/saved").then((r) => setViews(r.items || [])).catch(() => setViews([])); }
  useEffect(() => { loadViews(); }, []);
  async function saveView() {
    const name = await promptDialog("Name this view:"); if (!name) return;
    // A filter that came with a link (a number on Home) is part of what is on screen, so the view holds it too.
    const held = link ? Object.fromEntries(ORDER_LINK_KEYS.flatMap((k) => (sp.get(k) ? [[k, sp.get(k)!]] : []))) : undefined;
    try { await api.post("/orders/filters/saved", { name, params: { q, filter, quick, view, hiddenCols: [...colPrefs.hidden], fAssignee, fPriority, fScheduled, fCustomer, ...(held ? { link: held } : {}) }, is_shared: false }); loadViews(); }
    catch (e: any) { await alertDialog(e.message || "Couldn't save the view. Try again."); }
  }
  function applyView(v: SavedView) {
    const p = v.params || {};
    if (p.q != null) setQ(p.q); setFilter(p.filter ?? null); setQuick(asQuick(p.quick));
    // The view is what shows now: a link's filter from before ends, and the view's own (if it was saved with one) takes its place.
    const held: Record<string, string> = p.link && typeof p.link === "object" ? p.link : {};
    setSp((a) => { ORDER_LINK_KEYS.forEach((k) => { a.delete(k); if (typeof held[k] === "string") a.set(k, held[k]); }); return a; }, { replace: true });
    // Views saved before server paging stored the assignee's name; map it to the id.
    const a = p.fAssignee ?? "";
    setFAssignee(a && a !== "__none" ? (facets?.assignees.find((x) => x.id === a || x.name === a)?.id ?? a) : a); setFPriority(p.fPriority ?? ""); setFScheduled(p.fScheduled ?? ""); setFCustomer(p.fCustomer === "__none" ? "__none" : "");
    if (p.view) setView(p.view);
    if (Array.isArray(p.hiddenCols)) colPrefs.setHiddenColumns(p.hiddenCols);
    else if (Array.isArray(p.cols)) colPrefs.setHiddenColumns(OLD_COLS.filter((k) => !p.cols.includes(k)));
    setMenu(null);
  }
  async function deleteView(id: string, e: any) {
    e.stopPropagation();
    try { await api.del(`/orders/filters/saved/${id}`); loadViews(); } catch { /* ignore */ }
  }
  const moves = useMoves<Order>();
  async function moveTo(id: string, key: string) {
    const o = (orders || []).find((x) => x.id === id); if (!o || norm(o.status) === key) return;
    let reason: string | null = null;
    { const ds = droppedStatus(statuses, key); if (ds) { reason = await askCancelReason(ds.name); if (reason === null) return; } }
    setOrders((cur) => (cur || []).map((x) => x.id === id ? { ...x, status: key } : x)); // optimistic
    // A refused move (a comment or payment still needed…) says why instead of snapping back silently.
    moves.run(o, async () => {
      const r = await api.patch<any>(`/orders/${id}/status`, { status: key, reason: reason || undefined });
      void autoPrintIfClosed(id, r);
      return { ...o, status: key };
    }, (_saved, e) => {
      refetch();       // the numbers on the columns and above them change with the job
      if (e) alertDialog(`${e.message || "The status didn't change."} Open the job to finish it there.`, `${o.order_number || "This job"} can't move yet`);
    });
  }

  // Filters go to the server: the table fetches one page plus facet counts; the board fetches
  // capped open-order columns. Neither loads the whole shop any more.
  // Filters that came with a link stay in the address while they apply, and show above the list.
  const [sp, setSp] = useSearchParams();
  const link = orderLink(sp), linkKey = link ? JSON.stringify(link.params) : "";
  const clearLink = () => setSp((p) => { ORDER_LINK_KEYS.forEach((k) => p.delete(k)); return p; }, { replace: true });
  function filterParams() {
    const p = new URLSearchParams();
    if (dq) p.set("search", dq);
    if (fAssignee) p.set("assigned_to_id", fAssignee);
    if (quick) p.set("quick", quick);
    if (fPriority === "urgent") p.set("priority_min", "1"); else if (fPriority) p.set("priority", fPriority);
    if (fScheduled) p.set("scheduled", fScheduled);
    if (fCustomer) p.set("client_id", fCustomer);
    // A link's own filters (a number on Home) go last: they win over the quick number above the list.
    if (link) for (const [k, v] of Object.entries(link.params)) p.set(k, v);
    return p;
  }
  useEffect(() => {
    if (view === "scheduler") return;
    let live = true;
    const p = filterParams();
    if (view === "board") {
      // The open-jobs number and the technician filter come with the list's facets, not with the board.
      const f = new URLSearchParams(p); f.set("limit", "1"); f.set("facets", "true");
      api.get<Partial<Facets>>(`/orders?${f}`)
        .then((r) => live && setFacets({ status_counts: r.status_counts || {}, assignees: r.assignees || [], open_jobs: r.open_jobs ?? 0 }))
        .catch(() => { /* the board itself says what is wrong */ });
      p.set("per_column", "50");
      api.get<{ columns: { cards: BoardCard[] }[]; status_counts?: Record<string, number> }>(`/orders/board?${p}`)
        .then((r) => { if (!live || moves.busy()) return; setOrders(r.columns.flatMap((c) => c.cards || []).map(cardToOrder)); setBoardCounts(r.status_counts || {}); setErr(null); })
        .catch((e) => live && setErr(String(e.message || e)));
    } else {
      if (filter) p.set("status", filter);
      p.set("skip", String((woPage - 1) * WO_PAGE_SIZE)); p.set("limit", String(WO_PAGE_SIZE)); p.set("facets", "true");
      api.get<{ items: Order[]; total: number } & Partial<Facets>>(`/orders?${p}`)
        .then((r) => {
          if (!live) return;
          setOrders(r.items || []); setTotal(r.total || 0); setErr(null);
          setFacets({ status_counts: r.status_counts || {}, assignees: r.assignees || [], open_jobs: r.open_jobs ?? 0 });
        })
        .catch((e) => live && setErr(String(e.message || e)));
    }
    return () => { live = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [view, woPage, dq, filter, quick, fAssignee, fPriority, fScheduled, fCustomer, tick, linkKey]);
  // Stall badges only for the rows or cards on screen (the endpoint otherwise walks every open
  // order). The board can hold more cards than one request takes, so its ids go in chunks.
  const flagIds = view !== "scheduler" ? (orders || []).map((o) => o.id).join(",") : "";
  useEffect(() => {
    if (!flagIds) { setFlags({}); return; }
    let live = true;
    const ids = flagIds.split(","), chunks: string[][] = [];
    for (let i = 0; i < ids.length; i += 100) chunks.push(ids.slice(i, i + 100));
    Promise.all(chunks.map((c) => api.get<{ items: Record<string, { stalled: boolean; predicted_ready_at: string | null; over_by_min: number | null }> }>(`/orders/timing/flags?ids=${encodeURIComponent(c.join(","))}`)
      .then((r) => r.items || {}).catch(() => ({}))))
      .then((parts) => { if (live) setFlags(Object.assign({}, ...parts)); });
    return () => { live = false; };
  }, [flagIds]);
  const arrived = usePartArrivedFlags(flagIds ? flagIds.split(",") : [], tick);   // P3-05: "Part arrived" flags
  const stalledTag = (id: string) => flags[id]?.stalled ? (
    <span className="inline-flex" title={flags[id]?.over_by_min ? `About ${Math.round(flags[id]!.over_by_min!)} min over typical` : "Running long"}><Badge tone="danger" size="sm" className="gap-0.5"><M n="timer" c="text-xs" />Stalled</Badge></span>
  ) : null;
  function refetch() {
    setTick((t) => t + 1);
    api.get<QuickCounts>("/orders/quick-counts").then(setCounts).catch(() => setCounts(null));
  }
  useEffect(() => {
    refetch(); api.get<any>("/statuses").then((r) => setStatuses(r.items || r || [])).catch(loadFailed("statuses"));
    api.get<any>("/statuses?record_type=estimate").then((r) => setEstStatuses(r.items || r || [])).catch(loadFailed("statuses"));
  }, []);
  const stOf = (o: Order) => (o.is_estimate ? estStatuses : statuses).find((x) => norm(x.key || x.name) === norm(o.status))
    || [...statuses, ...estStatuses].find((x) => norm(x.key || x.name) === norm(o.status));
  // Deep-open from a scan (?open=<id>): open the WO drawer straight away, then clear the param.
  const openParam = sp.get("open");
  useEffect(() => {
    if (openParam) { setOpen({ id: openParam } as any); setSp((p) => { p.delete("open"); return p; }, { replace: true }); }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [openParam]);
  useEffect(() => {
    // Deep-link filters from Home KPI cards (?status=new, ?priority=urgent). Applied once,
    // then cleared so the URL stays clean and the user can change filters freely.
    const st = sp.get("status"), pr = sp.get("priority"), qk = asQuick(sp.get("quick") || (pr === "urgent" ? pr : "")), who = sp.get("assignee");
    if (st) setFilter(st.toLowerCase().replace(/\s+/g, "_"));
    if (qk) setQuick(qk); else if (pr) setFPriority(pr);
    if (who) setFAssignee(who);   // ?assignee=ID or __none: the Filter panel shows it and clears it
    // The four numbers above the list take over their own quick filter; the other link filters stay in the address.
    if (st || pr || qk || who) setSp((p) => { p.delete("status"); p.delete("priority"); p.delete("assignee"); if (qk) p.delete("quick"); return p; }, { replace: true });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const norm = (s?: string) => (s || "").toLowerCase().replace(/\s+/g, "_");
  // The board's endpoint takes no customer filter, so its cards are narrowed here (the list asks the server).
  const all = (orders || []).filter((o) => view !== "board" || fCustomer !== "__none" || !o.client?.id && !o.client?.name);
  // Rows are already filtered by the server; the board's status chip narrows its cards locally.
  // Jobs match but none came: the last page just emptied and the one before it is on its way.
  const pageBack = view === "table" && total > 0 && all.length === 0;
  const rows = view === "board" && filter ? all.filter((o) => norm(o.status) === filter) : all;
  // The calendar reads only dates, so a number clicked there opens the list it counts.
  // A link can carry a quick filter of its own (estimates waiting, unread messages). One of the
  // numbers above the list takes its place: the list can only be narrowed by one of them.
  const pickQuick = (k: Quick | "") => { setQuick(k); if (k && link?.params.quick) setSp((p) => { p.delete("quick"); return p; }, { replace: true }); if (view === "scheduler") setView("table"); };
  const assignees = facets?.assignees || [];
  const activeFacets = (fAssignee ? 1 : 0) + (fPriority ? 1 : 0) + (fScheduled ? 1 : 0) + (fCustomer ? 1 : 0);
  const statusCounts = view === "board" ? boardCounts : (facets?.status_counts || {});
  const countFor = (key: string) => Object.entries(statusCounts).reduce((n, [k, v]) => n + (norm(k) === key ? v : 0), 0);
  const countAll = Object.values(statusCounts).reduce((n, v) => n + v, 0);
  const filtersOn = !!(filter || quick || activeFacets || q.trim() || link);
  const clearFilters = () => { setFilter(null); setQuick(""); setFAssignee(""); setFPriority(""); setFScheduled(""); setFCustomer(""); setQ(""); if (link) clearLink(); };
  const emptyState = filtersOn ? (
    <EmptyState size="section" icon={<M n="search_off" c="text-lg" />} title="No work orders match these filters."
      action={<button onClick={clearFilters} className={controlClass("plain", false, "max-sm:h-11")}>Clear filters</button>} />
  ) : (
    <EmptyState size="section" icon={<M n="build" c="text-lg" />} title="No work orders yet."
      action={<Gate perm="can_create_tickets"><button onClick={() => setCreate("order")} className={controlClass("main", false, "max-sm:h-11")}><M n="add" c="text-base" />Order</button></Gate>} />
  );
  // Numbered pagination — table view only (board = kanban columns, scheduler = calendar).
  const woPages = Math.max(1, Math.ceil(total / WO_PAGE_SIZE));
  // The last page can empty itself when its jobs leave the filter: step back instead of showing nothing.
  useEffect(() => { if (view === "table" && orders && woPage > woPages) setWoPage(woPages); }, [view, orders, woPage, woPages]);
  // Back to page 1 when the filtered set or view changes; a selection never outlives the rows it was made on.
  useEffect(() => { setWoPage(1); setSel(new Set()); }, [q, filter, quick, view, fAssignee, fPriority, fScheduled, fCustomer, linkKey]);
  // A link filters the list; the calendar reads only dates, so the list is what opens.
  useEffect(() => { if (linkKey) setView((v) => (v === "scheduler" ? "table" : v)); }, [linkKey]);
  useEffect(() => { setSel(new Set()); }, [woPage]);

  function toggle(id: string) { setSel((s) => { const n = new Set(s); n.has(id) ? n.delete(id) : n.add(id); return n; }); }
  function toggleAll() { setSel((s) => s.size === rows.length && rows.length > 0 ? new Set() : new Set(rows.map((o) => o.id))); }
  // P2-04: every bulk action opens the preview (BulkPreview: dry run, what it sets off, confirm);
  // on success the Undo bar shows the result with the main "Undo". Rights are the single-job ones:
  // an action this role can't do is left out of the bar (22 Dec 2026, like Orderry).
  const [bulk, setBulk] = useState<BulkRequest | null>(null);
  const [undoRun, setUndoRun] = useState<UndoRun | null>(null);
  const [emps, setEmps] = useState<{ id: string; name: string; in_assignees?: boolean; active?: boolean }[] | null>(null);
  const canAssign = can("can_assign_staff"), canPriority = can("can_create_tickets"), canInvoice = can("can_create_invoices");
  function openAssign() { toggleMenu("bulk-assign"); loadEmps(); }
  function loadEmps() {
    if (!emps) api.get<any>("/staff/employees").then((r) => setEmps((r.items || r || []).filter((e: any) => e.active !== false && e.in_assignees !== false))).catch(loadFailed("the staff list"));
  }
  async function pickStatus(key: string, name: string) {
    closeMenu();
    let reason: string | null = null;
    { const ds = droppedStatus(statuses, key); if (ds) { reason = await askCancelReason(ds.name, sel.size); if (reason === null) return; } }
    setBulk({ action: "set_status", value: key, title: `Set status to ${name}`, reason: reason || undefined });
  }
  function bulkDone(r: BulkRunResult) {
    const req = bulk;
    setBulk(null); setSel(new Set()); refetch();
    if (!req) return;
    const n = r.updated ?? 0;
    const what = `${n} work order${n === 1 ? "" : "s"}`;
    const head = req.action === "set_status" ? `Status changed on ${what}` : req.action === "assign" ? `Assigned ${what}`
      : req.action === "set_priority" ? `Priority changed on ${what}` : req.action === "archive" ? `Archived ${what}`
      : req.action === "restore" ? `Restored ${what}` : (r.message || `Invoiced ${what}`);
    const skipped = r.skipped?.length ? `, ${r.skipped.length} skipped` : "";
    setUndoRun(r.run_id ? { runId: r.run_id, message: head + skipped, undoable: !!r.undoable } : null);
    if (!r.run_id) showNotice(head + skipped);
  }

  const urgency = (o: Order) => {
    const due = dueText(o.due_at, !["closed", "dropped"].includes(stOf(o)?.status_group || ""));
    if (!due) return null;
    if (due[1]) return "overdue" as const;
    return new Date(o.due_at!).getTime() - Date.now() < 24 * 60 * 60 * 1000 ? "due_soon" as const : null;
  };
  const colDefs: ColumnDef<Order>[] = [
    { key: "sel", label: <input type="checkbox" aria-label="Select all work orders" checked={rows.length > 0 && sel.size === rows.length} onChange={toggleAll} />, width: 42, resizable: false, draggable: false,
      render: (o) => <span onClick={(e) => e.stopPropagation()}><input type="checkbox" aria-label={`Select ${o.order_number || o.id}`} checked={sel.has(o.id)} onChange={() => toggle(o.id)} /></span> },
    { key: "priority", label: "Priority", sortField: "priority", width: 88, render: (o) => (o.priority || 0) >= 1 ? (
      <span className={`flex items-center gap-1 text-label font-medium ${(o.priority || 0) >= 2 ? "text-rose-700" : "text-amber-700"}`}><M n={(o.priority || 0) >= 2 ? "priority_high" : "flag"} c="text-sm" />{(o.priority || 0) >= 2 ? "Urgent" : "High"}</span>
    ) : null },
    { key: "order_id", label: "Work order", sortField: "order_number", width: 112, render: (o) => (
      <span className="inline-flex items-center gap-1.5 font-medium tabular-nums text-primary whitespace-nowrap">{o.order_number || o.id}
        {!!(o.client_msg_unread && o.client_msg_unread > 0) && <span role="img" aria-label={`${o.client_msg_unread} unread customer message${o.client_msg_unread === 1 ? "" : "s"}`} title={`${o.client_msg_unread} unread customer message${o.client_msg_unread === 1 ? "" : "s"}`} className="inline-flex items-center gap-0.5 text-xs font-semibold text-primary"><M n="forum" c="text-xs" />{o.client_msg_unread}</span>}
        {o.checklists_pending && <span role="img" aria-label="Checklist incomplete" title="Checklist incomplete" className="w-2 h-2 rounded-full bg-amber-500" />}
      </span>
    ) },
    { key: "client", label: "Customer", sortField: "client", width: 174, render: (o) => <span className="flex min-h-[42px] items-center gap-2.5"><Avatar name={o.client?.name} size={28} /><span className="min-w-0"><span className={`block truncate ${o.client?.name ? "font-medium text-ink-primary" : "text-ink-secondary"}`}>{o.client?.name || NO_CUSTOMER}</span>{o.client?.phone && <span className="text-xs font-normal text-ink-tertiary block truncate">{o.client.phone}</span>}</span></span> },
    ...(!assets ? [] : [{ key: "device", label: "Device / Asset", sortField: "device", width: 170, render: (o: Order) => <span className="text-ink-primary">{deviceName(o.device) === "—" ? "" : deviceName(o.device)}</span> }]),
    { key: "status", label: "Status", sortField: "status", width: 122, render: (o) => {
      const st = stOf(o), look = pill(o.status, st, true);
      return (
        <div className="flex flex-wrap items-center gap-x-1.5 gap-y-0.5">
          {sel.has(o.id) && !o.is_estimate
            ? <button type="button" title={`Set all ${sel.size} selected to ${st?.name || o.status}`} onClick={(e) => { e.stopPropagation(); pickStatus(norm(o.status), st?.name || o.status || ""); }} className="flex rounded-full max-w-full ring-2 ring-primary/40 hover:ring-primary">{look}</button>
            : look}
          {stalledTag(o.id)}<PartArrivedTag parts={arrived[o.id]} />
        </div>
      );
    } },
    { key: "assignee", label: "Technician", sortField: "assignee", width: 134, render: (o) => o.assigned_to?.name ? <span className="flex items-center gap-2"><Avatar personId={o.assigned_to.id} name={o.assigned_to.name} size={22} /><span className="min-w-0 truncate">{o.assigned_to.name}</span></span> : null },
    { key: "scheduled", label: "Scheduled", sortField: "scheduled_for", width: 108, render: (o) => o.scheduled_for ? <span className="whitespace-nowrap text-label text-ink-secondary">{fmtDay(o.scheduled_for)}</span> : null },
    { key: "due", label: "Due", sortField: "due_at", width: 100, render: (o) => {
      const urg = urgency(o);
      if (!urg) return o.due_at ? <span className="whitespace-nowrap text-label text-ink-secondary">{fmtDay(o.due_at)}</span> : null;
      return <span className={`flex items-center gap-1 whitespace-nowrap text-label font-medium ${urg === "overdue" ? "text-rose-700" : "text-amber-700"}`}><M n="schedule" c="text-sm shrink-0" />{dueText(o.due_at, true)?.[0]}</span>;
    } },
    { key: "estimate", label: "Total", sortField: "total", num: true, width: 94, render: (o) => <><span className="block tabular-nums font-medium text-ink-primary">{money(o.total)}</span>{o.owed != null && o.owed !== o.total && <span className="block text-xs text-ink-tertiary">{money(o.owed)} left</span>}</> },
  ];
  const colPrefs = useColumnPrefs("work-orders", colDefs);
  // The server sends the newest first; a header click sorts the rows on this page.
  const woSort = useClientSort<Order>();
  const pageRows = woSort.sorted(rows, (o, f) => f === "client" ? o.client?.name || NO_CUSTOMER : f === "device" ? deviceName(o.device) : f === "assignee" ? o.assigned_to?.name
    : f === "status" ? stOf(o)?.name || o.status : f === "priority" ? o.priority || 0 : o[f as keyof Order]);
  const orderLabel = (id: string) => (orders || []).find((o) => o.id === id)?.order_number || id.slice(0, 8);
  const bulkBtn = controlClass("plain");
  const rowItem = "flex min-h-[34px] w-full items-center gap-2 rounded-md px-2.5 py-1 text-left text-sm font-medium text-ink-primary outline-none hover:bg-slate-50 focus:bg-slate-50 max-sm:min-h-[44px]";
  const menuHead = "px-2.5 py-1 text-label text-ink-tertiary";
  const menuLine = "my-1 border-t border-hairline";
  const archiveReq = (): BulkRequest => ({ action: "archive", title: `Archive ${sel.size} work order${sel.size === 1 ? "" : "s"}` });
  // Archived orders overlay (backend: GET /orders/archived).
  const [archived, setArchived] = useState<any[] | null | "loading">(null);
  function openArchived() { setArchived("loading"); api.get<{ items: any[] }>("/orders/archived").then((r) => setArchived(r.items || [])).catch(() => setArchived([])); }
  async function restoreOne(id: string) {
    try { await api.post(`/orders/${id}/restore`, {}); openArchived(); refetch(); }
    catch (e: any) { await alertDialog(e.message || "Couldn't restore the work order. Try again."); }
  }

  return (
    <Shell title="Work orders">
      <div className="flex-1 space-y-4 overflow-y-auto px-6 pb-6 pt-5 max-sm:px-4">
        <QuickFilters mayOwe={can("can_view_finance") && can("can_view_invoices") && can("can_view_item_prices")} counts={counts} statuses={statuses} value={view === "scheduler" ? "" : quick} onChange={pickQuick} />

        {/* Toolbar: actions on the left (main one first), the view switch, then search and filters on the right. */}
        <div className="space-y-3">
          {link && view !== "scheduler" && <LinkFilter label={link.label} onClear={clearLink} />}
          <div className="flex flex-wrap items-center gap-2.5">
            <Gate perm="can_create_tickets"><button onClick={() => setCreate("order")} className={controlClass("main", false, "max-sm:h-11")}><M n="add" c="text-base" />Order</button></Gate>
            <Gate perm="can_create_estimates"><button onClick={() => setCreate("estimate")} className={toolBtn}><M n="add" c="text-base text-ink-tertiary" />Estimate</button></Gate>
            <button data-wo-menu="views" aria-expanded={menu === "views"} aria-label="Saved views" title="Saved views" onClick={() => toggleMenu("views")} className={toolBtn}><M n="bookmark" c="text-base text-ink-tertiary" /><span className="hidden min-[1440px]:inline">Saved views</span></button>
            <button onClick={openArchived} aria-label="Archived" title="Archived" className={toolBtn}><M n="inventory" c="text-base text-ink-tertiary" /><span className="hidden min-[1440px]:inline">Archived</span></button>
            <ViewSwitch tight label="View" value={view} onChange={setView} views={[{ id: "table", label: "Table", icon: "table_rows" }, { id: "board", label: "Board", icon: "view_kanban" }, { id: "scheduler", label: "Scheduler", icon: "calendar_month" }]} />
            <div className="form-sheet ml-auto flex shrink-0 items-center gap-2.5 max-sm:w-full">
              <div className="relative w-56 max-sm:w-auto max-sm:flex-1"><M n="search" c="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-base text-ink-tertiary" /><input value={q} onChange={(e) => setQ(e.target.value)} className="glass-input w-full !pl-9" aria-label="Search work orders" placeholder="Search work orders…" /></div>
              <button data-wo-menu="filter" aria-expanded={menu === "filter"} aria-label="Filter" title="Filter" onClick={() => toggleMenu("filter")} className={`${toolBtn} ${activeFacets ? "!bg-blue-50 !text-primary" : ""}`}>{/* The count takes the icon's place, so Search never shifts when a filter is applied. */}<span className="grid h-[18px] w-[18px] place-items-center">{activeFacets ? <span className="grid h-full w-full place-items-center rounded bg-primary text-xs leading-none text-white tabular-nums">{activeFacets}</span> : <M n="filter_list" c="text-base text-ink-tertiary" />}</span><span className="max-[1023px]:hidden">Filter</span></button>
            </div>
          </div>
          {menu === "views" && (
            <FloatingMenu anchorSel='[data-wo-menu="views"]' onClose={closeMenu} width={240}>
              <button onClick={() => { closeMenu(); saveView(); }} className={`${rowItem} !text-primary`}><M n="add" c="text-base" />Save current view</button>
              <div className={menuLine} />
              {views.length === 0 && <EmptyState size="inline" className="px-2" title="No saved views yet." />}
              {views.map((v) => (
                <div key={v.id} className="group flex items-center gap-1 rounded-md hover:bg-slate-50 focus-within:bg-slate-50">
                  <button onClick={() => applyView(v)} className={`${rowItem} min-w-0 flex-1`}>
                    <M n="bookmark_added" c="text-base text-ink-tertiary" /><span className="truncate">{v.name}</span>
                  </button>
                  {v.mine && <button aria-label={`Delete view ${v.name}`} title="Delete view" onClick={(e) => deleteView(v.id, e)} className="mr-1 w-6 h-6 grid place-items-center rounded-md opacity-0 group-hover:opacity-100 focus:opacity-100 focus-visible:ring-2 focus-visible:ring-primary/40 outline-none text-ink-tertiary hover:text-rose-600"><M n="delete" c="text-xs" /></button>}
                </div>
              ))}
            </FloatingMenu>
          )}
          {menu === "filter" && (
            <FloatingMenu anchorSel='[data-wo-menu="filter"]' onClose={closeMenu} width={256}>
              <div className="form-sheet space-y-3.5 p-2">
                <div className="flex items-center justify-between"><span className="text-sm font-medium text-ink-primary">Filter work orders</span>{activeFacets ? <button onClick={() => { setFAssignee(""); setFPriority(""); setFScheduled(""); setFCustomer(""); }} className="hit44 text-label font-medium text-primary hover:underline">Clear</button> : null}</div>
                <label className="block space-y-1.5"><span className="text-label font-medium text-ink-secondary">Technician</span>
                  <TeklySelect value={fAssignee} onChange={(e) => setFAssignee(e.target.value)} className="glass-input w-full"><option value="">Any</option><option value="__none">Unassigned</option>{assignees.map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}</TeklySelect></label>
                {fAssignee && fAssignee !== "__none" && (
                  <JobLabelsButton pick={{ assignedToId: fAssignee }} label="Print QR labels for all their open jobs" className="text-label font-medium text-primary hover:underline text-left" />
                )}
                <label className="block space-y-1.5"><span className="text-label font-medium text-ink-secondary">Priority</span>
                  <TeklySelect value={fPriority} onChange={(e) => setFPriority(e.target.value)} className="glass-input w-full"><option value="">Any</option><option value="0">Normal</option><option value="1">High</option><option value="2">Urgent</option><option value="urgent">High or urgent</option></TeklySelect></label>
                {view !== "scheduler" && <label className="block space-y-1.5"><span className="text-label font-medium text-ink-secondary">Scheduling</span>
                  <TeklySelect value={fScheduled} onChange={(e) => setFScheduled(e.target.value as "" | "yes" | "no")} className="glass-input w-full"><option value="">Any</option><option value="yes">Scheduled</option><option value="no">Unscheduled</option></TeklySelect></label>}
                {view !== "scheduler" && <label className="block space-y-1.5"><span className="text-label font-medium text-ink-secondary">Customer</span>
                  <TeklySelect value={fCustomer} onChange={(e) => setFCustomer(e.target.value as "" | "__none")} className="glass-input w-full"><option value="">Any</option><option value="__none">No customer</option></TeklySelect></label>}
              </div>
            </FloatingMenu>
          )}
          {/* Status chips. In the scheduler they narrow the dates on screen; their counts are for the
              whole list, so they aren't shown there. */}
          <div role="group" aria-label="Status" className="-mx-4 flex items-center gap-1 overflow-x-auto px-4 py-0.5 sm:mx-0 sm:flex-wrap sm:overflow-visible sm:px-0">
            {[{ id: "__all", k: null as string | null, name: "All", n: countAll }, ...statuses.map((s) => { const k = s.key || norm(s.name); return { id: s.id, k, name: s.name || k, n: countFor(k) }; })].map((c) => {
              const on = filter === c.k;
              return (
                <button key={c.id} onClick={() => setFilter(c.k)} aria-pressed={on}
                  className={`hit44 inline-flex h-[34px] shrink-0 items-center gap-1.5 whitespace-nowrap rounded-md px-3 text-sm font-medium transition-colors max-sm:h-11 ${on ? "bg-white text-primary shadow-control" : "text-ink-secondary hover:bg-slate-100 hover:text-ink-primary"}`}>
                  {c.name}{view !== "scheduler" && <>{" "}<span className={`font-normal tabular-nums ${on ? "text-primary" : "text-ink-tertiary"}`}>{orders || facets ? c.n : "\u00a0"}</span></>}
                </button>
              );
            })}
          </div>
        </div>

        {menu === "bulk-status" && (
          <FloatingMenu anchorSel={bulkAnchor("bulk-status")} onClose={closeMenu} width={220}>
            <div className={menuHead}>Set status to</div>
            {statuses.map((st) => <button key={st.id} onClick={() => pickStatus(st.key || norm(st.name), st.name || st.key || "")} className={rowItem}>{pill(st.key, st, true)}</button>)}
          </FloatingMenu>
        )}
        {menu === "bulk-assign" && canAssign && (
          <FloatingMenu anchorSel={bulkAnchor("bulk-assign")} onClose={closeMenu} width={220}>
            <div className={menuHead}>Assign to</div>
            {!emps && <div className={menuHead}>Loading…</div>}
            {(emps || []).map((e) => <button key={e.id} onClick={() => { closeMenu(); setBulk({ action: "assign", value: e.id, title: `Assign to ${e.name}` }); }} className={rowItem}><Avatar name={e.name} size={20} />{e.name}</button>)}
            <div className={menuLine} />
            <button onClick={() => { closeMenu(); setBulk({ action: "assign", value: "", title: "Remove the technician" }); }} className={`${rowItem} !text-ink-secondary`}>Nobody (unassign)</button>
          </FloatingMenu>
        )}
        {menu === "bulk-priority" && canPriority && (
          <FloatingMenu anchorSel={bulkAnchor("bulk-priority")} onClose={closeMenu} width={200}>
            {([["0", "Normal"], ["1", "High"], ["2", "Urgent, same day"]] as const).map(([v, l]) => (
              <button key={v} onClick={() => { closeMenu(); setBulk({ action: "set_priority", value: v, title: `Set priority to ${l}` }); }} className={rowItem}>{l}</button>
            ))}
          </FloatingMenu>
        )}
        {rowAt && <span data-wo-menu="row" aria-hidden="true" className="fixed w-px h-px" style={{ left: rowAt.x, top: rowAt.y }} />}
        {rowAt && menu === "row" && (
          <FloatingMenu key={`${rowAt.x}-${rowAt.y}`} anchorSel='[data-wo-menu="row"]' onClose={closeMenu} width={208}>
            <div className={menuHead}>{sel.size} selected</div>
            <button onClick={() => setMenu("bulk-status")} className={rowItem}><M n="flag" c="text-base text-ink-tertiary" />Change status</button>
            {canAssign && <button onClick={() => { setMenu("bulk-assign"); loadEmps(); }} className={rowItem}><M n="engineering" c="text-base text-ink-tertiary" />Assign</button>}
            {canPriority && <button onClick={() => setMenu("bulk-priority")} className={rowItem}><M n="priority_high" c="text-base text-ink-tertiary" />Priority</button>}
            <button onClick={() => { closeMenu(); printReceipts(rows.filter((o) => sel.has(o.id)), (o) => stOf(o)?.name); }} className={rowItem}><M n="print" c="text-base text-ink-tertiary" />Print receipts</button>
            {canArchive && <button onClick={() => { closeMenu(); setBulk(archiveReq()); }} className={rowItem}><M n="archive" c="text-base text-ink-tertiary" />Archive</button>}
            <div className={menuLine} />
            <button onClick={() => { closeMenu(); setSel(new Set()); }} className={rowItem}><M n="close" c="text-base text-ink-tertiary" />Clear selection</button>
          </FloatingMenu>
        )}
        {menu === "bulk-more" && (
          <FloatingMenu anchorSel='[data-wo-menu="bulk-more"]' onClose={closeMenu} width={248}>
            {canInvoice && <button onClick={() => { closeMenu(); setBulk({ action: "group_invoice", title: "One invoice per customer" }); }} className={rowItem}>
              One invoice per customer
            </button>}
            <button disabled className="flex w-full flex-col items-start rounded-md px-2.5 py-1.5 text-left text-sm font-medium text-ink-disabled outline-none cursor-not-allowed">
              Restore<span className="text-xs font-normal text-ink-tertiary">These aren't archived. Open Archived to restore work orders.</span>
            </button>
            <div className={menuLine} />
            <button onClick={() => { closeMenu(); printReceipts(rows.filter((o) => sel.has(o.id)), (o) => stOf(o)?.name); }} className={rowItem}>Print receipts</button>
            <JobLabelsButton pick={{ orderIds: [...sel] }} label="Print QR labels" className={rowItem} />
          </FloatingMenu>
        )}
        {bulk && <BulkPreview ids={[...sel]} req={bulk} labelOf={orderLabel} onClose={() => setBulk(null)} onDone={bulkDone} />}
        {undoRun && <UndoBar key={undoRun.runId} run={undoRun} onClose={() => setUndoRun(null)} onUndone={refetch} />}

        {/* Table */}
        {view === "table" && (
        <div className="sheet-table overflow-hidden rounded-lg bg-white shadow-control">
          {/* Phones: one card per order instead of the wide table. */}
          <ul className="sm:hidden divide-y divide-hairline" aria-label="Work orders">
            {err && <li className="p-4 text-sm text-status-overdue-ink">Couldn't load the work orders. {err}</li>}
            {(!orders || pageBack) && !err && <li className="p-4 text-sm text-ink-tertiary">Loading orders…</li>}
            {orders && !pageBack && rows.length === 0 && <li>{emptyState}</li>}
            {pageRows.map((o) => (
              <li key={o.id}>
                <button onClick={() => setOpen(o)} className={`w-full text-left px-4 py-3.5 flex flex-col gap-0.5 hover:bg-slate-50 ${sel.has(o.id) ? "bg-primary/5" : ""}`}>
                  <span className="flex items-center gap-2">
                    <span className={`truncate text-sm font-medium ${o.client?.name ? "text-ink-primary" : "text-ink-secondary"}`}>{o.client?.name || NO_CUSTOMER}</span>
                    {!!(o.client_msg_unread) && <span role="img" className="h-1.5 w-1.5 shrink-0 rounded-full bg-primary" aria-label="Unread customer message" />}
                    <span className="ml-auto flex shrink-0">{pill(o.status, stOf(o), true)}</span>
                  </span>
                  <span className="flex items-baseline gap-2 text-label text-ink-secondary">
                    <span className="min-w-0 truncate"><span className="mr-2 font-medium tabular-nums text-primary">{o.order_number || o.id}</span>{[deviceName(o.device), o.assigned_to?.name].filter((x) => x && x !== "—").join(" · ")}</span>
                    <span className="ml-auto shrink-0 font-medium tabular-nums text-ink-primary">{o.owed != null && o.owed !== o.total ? `${money(o.owed)} of ${money(o.total)}` : money(o.total)}</span>
                  </span>
                </button>
              </li>
            ))}
          </ul>
          <div className="hidden sm:block">
            <DataTable<Order>
              columns={colPrefs.columns}
              columnWidths={colPrefs.columnWidths}
              onResize={colPrefs.onResize}
              onReorder={colPrefs.onReorder}
              allColumns={colPrefs.allColumns}
              hidden={colPrefs.hidden}
              onToggleColumn={colPrefs.toggleColumn}
              rows={pageRows}
              rowKey={(o) => o.id}
              sort={woSort.sort}
              onSort={woSort.onSort}
              loading={!orders || pageBack}
              error={err ? <div className="py-6 px-4 text-status-overdue-ink">Couldn't load the work orders. {err}</div> : undefined}
              onRowClick={(o) => setOpen(o)}
              selection={{ count: sel.size, onClear: () => setSel(new Set()), label: "Selected work orders", actions: <>
                {/* P2-04: at most five actions, the rest under More. Each opens the preview. */}
                <button data-wo-menu="bulk-status" aria-expanded={menu === "bulk-status"} onClick={() => toggleMenu("bulk-status")} className={bulkBtn}><M n="flag" c="text-sm" />Status<M n="expand_more" c="text-sm" /></button>
                {canAssign && <button data-wo-menu="bulk-assign" aria-expanded={menu === "bulk-assign"} onClick={openAssign} className={bulkBtn}><M n="engineering" c="text-sm" />Assign<M n="expand_more" c="text-sm" /></button>}
                {canPriority && <button data-wo-menu="bulk-priority" aria-expanded={menu === "bulk-priority"} onClick={() => toggleMenu("bulk-priority")} className={bulkBtn}><M n="priority_high" c="text-sm" />Priority<M n="expand_more" c="text-sm" /></button>}
                {canInvoice && <button onClick={() => setBulk({ action: "create_invoice", title: "Create an invoice for each work order" })} className={bulkBtn}><M n="request_quote" c="text-sm" />Invoice</button>}
                {canArchive && <button onClick={() => setBulk(archiveReq())} className={bulkBtn}><M n="archive" c="text-sm" />Archive</button>}
                <button data-wo-menu="bulk-more" aria-expanded={menu === "bulk-more"} onClick={() => toggleMenu("bulk-more")} className={bulkBtn}><M n="more_horiz" c="text-sm" />More</button>
              </> }}
              onRowContextMenu={(o, e) => { if (!sel.has(o.id)) return; e.preventDefault(); setRowAt({ x: e.clientX, y: e.clientY }); setMenu("row"); }}
              rowClassName={(o) => [sel.has(o.id) ? "bg-primary/5" : "", urgency(o) === "overdue" ? "urg-overdue" : urgency(o) === "due_soon" ? "urg-soon" : ""].join(" ").trim()}
              emptyState={emptyState}
            />
          </div>
          {orders && rows.length > 0 && <Pager total={total} page={Math.min(woPage, woPages)} pageSize={WO_PAGE_SIZE} onPage={setWoPage} noun="work orders" sheet />}
        </div>
        )}

        {view === "board" && (
          <BoardView statuses={statuses} rows={rows} countFor={countFor} norm={norm} onOpen={setOpen} onStatusChange={moveTo} canMove={can("can_edit_tickets")}
            tags={(o) => (flags[o.id]?.stalled || arrived[o.id]) ? <>{stalledTag(o.id)}<PartArrivedTag parts={arrived[o.id]} /></> : null} />
        )}

        {view === "scheduler" && (
          <SchedulerView allOrders={all} filters={{ q: dq, assignee: fAssignee, priority: fPriority, status: filter, assigneeName: facets?.assignees.find((a) => a.id === fAssignee)?.name }} canMove={can("can_edit_tickets")} canAssign={canAssign} stOf={stOf} onOpen={setOpen} onRefetch={refetch} refreshKey={tick}
            onCreate={can("can_create_tickets") ? (pf) => { setCreatePrefill(pf); setCreate("order"); } : undefined} />
        )}
      </div>

      {open && <WODrawer key={open.id} order={open} onClose={() => setOpen(null)} onChanged={refetch} />}
      {create && <CreateOrderDrawer isEstimate={create === "estimate"} prefillAssignee={createPrefill?.assigneeId} prefillScheduledFor={createPrefill?.scheduledFor} onClose={() => { setCreate(null); setCreatePrefill(null); }} onCreated={refetch} />}
      {archived !== null && (
        <Drawer title="Archived work orders" label="Archived work orders" onClose={() => setArchived(null)} size="md" z={50} flush>
            <div className="p-4 text-sm">
              {archived === "loading" && <p className="text-ink-tertiary p-4">Loading…</p>}
              {Array.isArray(archived) && archived.length === 0 && <p className="text-ink-tertiary p-4">No archived work orders.</p>}
              {Array.isArray(archived) && archived.length > 0 && (
                <div className="divide-y divide-hairline overflow-hidden rounded-lg bg-white shadow-control">
                  {archived.map((o) => (
                    <div key={o.id} className="px-4 py-2.5 flex items-center gap-3">
                      <span className="font-medium tabular-nums text-ink-primary">{o.order_number || o.id?.slice(0, 8)}</span>
                      <span className="flex-1 text-ink-secondary truncate">{[o.client, o.archive_reason].filter(Boolean).join(" · ")}</span>
                      <span className="text-ink-tertiary capitalize">{stOf(o)?.name || (o.status || "").replace(/_/g, " ")}</span>
                      {canArchive && <button onClick={() => restoreOne(o.id)} className={controlClass("plain")}><M n="restore" c="text-base text-ink-tertiary" />Restore</button>}
                    </div>
                  ))}
                </div>
              )}
            </div>
        </Drawer>
      )}
    </Shell>
  );
}
