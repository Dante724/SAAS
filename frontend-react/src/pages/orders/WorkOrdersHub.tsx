import { NO_CUSTOMER } from "../../lib/noCustomer";
import { askCancelReason, droppedStatus } from "../../lib/cancelReason";
import DataTable, { useColumnPrefs, type ColumnDef } from "../../components/DataTable";
import { TableCount, useClientSort } from "../../components/Table";
import TeklySelect from "../../components/TeklySelect";
import { buttonClass } from "../../components/Button";
import Drawer from "../../components/Drawer";
import { fmtDay } from "../../lib/serverTime";
import PageSummary, { type SummaryStat } from "../../components/PageSummary";
import { useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";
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

type Kpis = { new?: number; urgent?: number; overdue?: number; receivables?: number };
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
  const toolBtn = buttonClass("secondary", "md", "flex-shrink-0");
  const [fAssignee, setFAssignee] = useState("");              // "" any · "__none" unassigned · else employee id
  const [fPriority, setFPriority] = useState("");              // "" any · "0"|"1"|"2" · "urgent" = 1 or 2
  const [kpis, setKpis] = useState<Kpis | null>(null);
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
    try { await api.post("/orders/filters/saved", { name, params: { q, filter, view, hiddenCols: [...colPrefs.hidden], fAssignee, fPriority, fScheduled, fCustomer }, is_shared: false }); loadViews(); }
    catch (e: any) { await alertDialog(e.message || "Couldn't save the view. Try again."); }
  }
  function applyView(v: SavedView) {
    const p = v.params || {};
    if (p.q != null) setQ(p.q); setFilter(p.filter ?? null);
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
  function filterParams() {
    const p = new URLSearchParams();
    if (dq) p.set("search", dq);
    if (fAssignee) p.set("assigned_to_id", fAssignee);
    if (fPriority === "urgent") p.set("priority_min", "1"); else if (fPriority) p.set("priority", fPriority);
    if (fScheduled) p.set("scheduled", fScheduled);
    if (fCustomer) p.set("client_id", fCustomer);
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
  }, [view, woPage, dq, filter, fAssignee, fPriority, fScheduled, fCustomer, tick]);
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
    // Same numbers as the Home dashboard (one server-side definition of urgent/overdue).
    api.get<{ kpis?: Kpis }>("/reports/company-dashboard").then((r) => setKpis(r.kpis || {})).catch(() => setKpis(null));
  }
  useEffect(() => {
    refetch(); api.get<any>("/statuses").then((r) => setStatuses(r.items || r || [])).catch(loadFailed("statuses"));
    api.get<any>("/statuses?record_type=estimate").then((r) => setEstStatuses(r.items || r || [])).catch(loadFailed("statuses"));
  }, []);
  const stOf = (o: Order) => (o.is_estimate ? estStatuses : statuses).find((x) => norm(x.key || x.name) === norm(o.status))
    || [...statuses, ...estStatuses].find((x) => norm(x.key || x.name) === norm(o.status));
  // Deep-open from a scan (?open=<id>): open the WO drawer straight away, then clear the param.
  const [sp, setSp] = useSearchParams();
  const openParam = sp.get("open");
  useEffect(() => {
    if (openParam) { setOpen({ id: openParam } as any); setSp((p) => { p.delete("open"); return p; }, { replace: true }); }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [openParam]);
  useEffect(() => {
    // Deep-link filters from Home KPI cards (?status=new, ?priority=urgent). Applied once,
    // then cleared so the URL stays clean and the user can change filters freely.
    const st = sp.get("status"), pr = sp.get("priority");
    if (st) setFilter(st.toLowerCase().replace(/\s+/g, "_"));
    if (pr) setFPriority(pr);
    if (st || pr) setSp((p) => { p.delete("status"); p.delete("priority"); return p; }, { replace: true });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const norm = (s?: string) => (s || "").toLowerCase().replace(/\s+/g, "_");
  // The board's endpoint takes no customer filter, so its cards are narrowed here (the list asks the server).
  const all = (orders || []).filter((o) => view !== "board" || fCustomer !== "__none" || !o.client?.id && !o.client?.name);
  // Rows are already filtered by the server; the board's status chip narrows its cards locally.
  const rows = view === "board" && filter ? all.filter((o) => norm(o.status) === filter) : all;
  const dash = (n?: number) => (kpis && n != null ? String(n) : "\u00a0");
  const kpiStats: SummaryStat[] = [
    { label: "Open jobs", value: facets ? String(facets.open_jobs) : "\u00a0", onClick: () => { setFilter(null); setFPriority(""); }, active: !filter && !fPriority },
    { label: "Urgent", value: dash(kpis?.urgent), onClick: () => setFPriority(fPriority === "urgent" ? "" : "urgent"), active: fPriority === "urgent" },
    { label: "Late", value: dash(kpis?.overdue), tone: "bad", zero: !kpis?.overdue },
    { label: "To collect", value: kpis?.receivables != null ? money(kpis.receivables) : "\u00a0" },
  ];
  const assignees = facets?.assignees || [];
  const activeFacets = (fAssignee ? 1 : 0) + (fPriority ? 1 : 0) + (fScheduled ? 1 : 0) + (fCustomer ? 1 : 0);
  const statusCounts = view === "board" ? boardCounts : (facets?.status_counts || {});
  const countFor = (key: string) => Object.entries(statusCounts).reduce((n, [k, v]) => n + (norm(k) === key ? v : 0), 0);
  const countAll = Object.values(statusCounts).reduce((n, v) => n + v, 0);
  const filtersOn = !!(filter || activeFacets || q.trim());
  const clearFilters = () => { setFilter(null); setFAssignee(""); setFPriority(""); setFScheduled(""); setFCustomer(""); setQ(""); };
  const emptyState = filtersOn ? (
    <EmptyState size="section" icon={<M n="search_off" c="text-lg" />} title="No work orders match these filters."
      action={<button onClick={clearFilters} className={buttonClass("secondary", "md")}>Clear filters</button>} />
  ) : (
    <EmptyState size="section" icon={<M n="build" c="text-lg" />} title="No work orders yet."
      action={<Gate perm="can_create_tickets"><button onClick={() => setCreate("order")} className="hit44 h-9 px-3.5 rounded-xl bg-primary text-white text-xs font-semibold shadow-clay-sm hover:brightness-110 inline-flex items-center gap-1.5"><M n="add" c="text-sm" />Order</button></Gate>} />
  );
  // Numbered pagination — table view only (board = kanban columns, scheduler = calendar).
  const woPages = Math.max(1, Math.ceil(total / WO_PAGE_SIZE));
  // Back to page 1 when the filtered set or view changes; a selection never outlives the rows it was made on.
  useEffect(() => { setWoPage(1); setSel(new Set()); }, [q, filter, view, fAssignee, fPriority, fScheduled, fCustomer]);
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
    { key: "sel", label: <input type="checkbox" aria-label="Select all work orders" checked={rows.length > 0 && sel.size === rows.length} onChange={toggleAll} />, width: 48, resizable: false, draggable: false,
      render: (o) => <span onClick={(e) => e.stopPropagation()}><input type="checkbox" aria-label={`Select ${o.order_number || o.id}`} checked={sel.has(o.id)} onChange={() => toggle(o.id)} /></span> },
    { key: "priority", label: "Priority", sortField: "priority", width: 84, render: (o) => (o.priority || 0) >= 1 ? (
      <span className={`inline-flex items-center gap-1 text-xs font-semibold ${(o.priority || 0) >= 2 ? "text-rose-600" : "text-amber-700"}`}><M n={(o.priority || 0) >= 2 ? "priority_high" : "flag"} c="text-sm" />{(o.priority || 0) >= 2 ? "Urgent" : "High"}</span>
    ) : null },
    { key: "order_id", label: "Work order", sortField: "order_number", width: 114, render: (o) => (
      <span className="inline-flex items-center gap-1.5 font-medium tabular-nums text-primary whitespace-nowrap">{o.order_number || o.id}
        {!!(o.client_msg_unread && o.client_msg_unread > 0) && <span role="img" aria-label={`${o.client_msg_unread} unread customer message${o.client_msg_unread === 1 ? "" : "s"}`} title={`${o.client_msg_unread} unread customer message${o.client_msg_unread === 1 ? "" : "s"}`} className="inline-flex items-center gap-0.5 text-xs font-semibold text-primary"><M n="forum" c="text-xs" />{o.client_msg_unread}</span>}
        {o.checklists_pending && <span role="img" aria-label="Checklist incomplete" title="Checklist incomplete" className="w-2 h-2 rounded-full bg-amber-500" />}
      </span>
    ) },
    { key: "client", label: "Customer", sortField: "client", width: 188, render: (o) => <span className="flex items-center gap-2.5"><Avatar name={o.client?.name} size={30} /><span className="min-w-0"><span className={`block text-sm truncate ${o.client?.name ? "font-semibold text-ink-primary" : "text-ink-secondary"}`}>{o.client?.name || NO_CUSTOMER}</span>{o.client?.phone && <span className="text-xs font-normal text-ink-tertiary block truncate">{o.client.phone}</span>}</span></span> },
    ...(!assets ? [] : [{ key: "device", label: "Device / Asset", sortField: "device", width: 134, render: (o: Order) => <span className="text-ink-primary font-semibold">{deviceName(o.device) === "—" ? "" : deviceName(o.device)}</span> }]),
    { key: "status", label: "Status", sortField: "status", width: 140, render: (o) => {
      const st = stOf(o), look = pill(o.status, st);
      return (
        <div className="flex flex-wrap items-center gap-1.5">
          {sel.has(o.id) && !o.is_estimate
            ? <button type="button" title={`Set all ${sel.size} selected to ${st?.name || o.status}`} onClick={(e) => { e.stopPropagation(); pickStatus(norm(o.status), st?.name || o.status || ""); }} className="rounded-full max-w-full ring-2 ring-primary/40 hover:ring-primary">{look}</button>
            : look}
          {stalledTag(o.id)}<PartArrivedTag parts={arrived[o.id]} />
        </div>
      );
    } },
    { key: "assignee", label: "Technician", sortField: "assignee", width: 130, render: (o) => o.assigned_to?.name ? <span className="flex items-center gap-2"><Avatar personId={o.assigned_to.id} name={o.assigned_to.name} size={22} />{o.assigned_to.name}</span> : null },
    { key: "scheduled", label: "Scheduled", sortField: "scheduled_for", width: 108, render: (o) => o.scheduled_for ? fmtDay(o.scheduled_for) : null },
    { key: "due", label: "Due", sortField: "due_at", width: 118, render: (o) => {
      const urg = urgency(o);
      if (!urg) return o.due_at ? fmtDay(o.due_at) : null;
      return <span className={`inline-flex items-center gap-1 text-xs font-semibold ${urg === "overdue" ? "text-rose-600" : "text-amber-700"}`}><M n="schedule" c="text-sm" />{dueText(o.due_at, true)?.[0]}</span>;
    } },
    { key: "estimate", label: "Total", sortField: "total", num: true, width: 92, render: (o) => <span className="tabular-nums font-semibold text-ink-primary">{money(o.total)}</span> },
  ];
  const colPrefs = useColumnPrefs("work-orders", colDefs);
  // The server sends the newest first; a header click sorts the rows on this page.
  const woSort = useClientSort<Order>();
  const pageRows = woSort.sorted(rows, (o, f) => f === "client" ? o.client?.name || NO_CUSTOMER : f === "device" ? deviceName(o.device) : f === "assignee" ? o.assigned_to?.name
    : f === "status" ? stOf(o)?.name || o.status : f === "priority" ? o.priority || 0 : o[f as keyof Order]);
  const orderLabel = (id: string) => (orders || []).find((o) => o.id === id)?.order_number || id.slice(0, 8);
  const bulkBtn = buttonClass("secondary", "sm");
  const rowItem = "w-full flex items-center gap-2 px-2 py-1.5 rounded-lg hover:bg-slate-50 focus:bg-slate-50 outline-none text-left text-xs font-medium text-ink-primary";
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
      <div className="flex-1 overflow-y-auto p-6 space-y-4">
        <PageSummary stats={kpiStats} />

        {/* Toolbar: actions on the left (main one first), the view switch, then search and filters on the right. */}
        <div className="bg-white rounded-2xl border border-slate-200/90 shadow-clay-card p-4 space-y-3.5">
          <div className="flex flex-wrap items-center gap-2">
            <Gate perm="can_create_tickets"><button onClick={() => setCreate("order")} className="hit44 h-9 px-3.5 rounded-xl bg-primary text-white text-xs font-semibold shadow-clay-sm hover:brightness-110 flex items-center gap-1.5 whitespace-nowrap transition-all"><M n="add" c="text-sm" />Order</button></Gate>
            <Gate perm="can_create_estimates"><button onClick={() => setCreate("estimate")} className={toolBtn}><M n="add" c="text-sm" />Estimate</button></Gate>
            <button data-wo-menu="views" aria-expanded={menu === "views"} aria-label="Saved views" title="Saved views" onClick={() => toggleMenu("views")} className={toolBtn}><M n="bookmark" c="text-sm" /><span className="hidden 2xl:inline">Saved views</span></button>
            <button onClick={openArchived} aria-label="Archived" title="Archived" className={toolBtn}><M n="inventory" c="text-sm" /><span className="hidden 2xl:inline">Archived</span></button>
            <div className="h-9 flex items-center bg-slate-100 p-0.5 rounded-xl border border-slate-200/70 text-xs flex-shrink-0" role="group" aria-label="View">
              {([["table", "table_rows", "Table"], ["board", "view_kanban", "Board"], ["scheduler", "calendar_month", "Scheduler"]] as const).map(([v, icon, label]) => (
                <button key={v} onClick={() => setView(v)} aria-label={label} title={label} aria-pressed={view === v}
                  className={`hit44 h-full px-2.5 rounded-lg font-semibold flex items-center gap-1 ${view === v ? "bg-white text-ink-primary shadow-xs" : "text-ink-tertiary hover:text-ink-primary"}`}><M n={icon} c="text-xs" /><span className="hidden 2xl:inline">{label}</span></button>
              ))}
            </div>
            <div className="ml-auto flex shrink-0 items-center gap-2">
              <div className="relative w-56"><M n="search" c="absolute left-3 top-1/2 -translate-y-1/2 text-ink-tertiary text-sm pointer-events-none" /><input value={q} onChange={(e) => setQ(e.target.value)} className="glass-input h-9 w-full rounded-xl pl-9 pr-3 text-sm" aria-label="Search work orders" placeholder="Search work orders…" /></div>
              <button data-wo-menu="filter" aria-expanded={menu === "filter"} aria-label="Filter" title="Filter" onClick={() => toggleMenu("filter")} className={`${toolBtn} flex-shrink-0 ${activeFacets ? "!bg-primary/10 !text-primary !border-primary/30" : ""}`}><M n="filter_list" c="text-sm" /><span className="hidden xl:inline">Filter</span>{/* The count keeps its space (hidden at 0), so Search never shifts when a filter is applied. */}<span className={`ml-0.5 px-1.5 rounded-lg bg-primary text-white text-xs font-semibold tabular-nums ${activeFacets ? "" : "invisible"}`} aria-hidden={!activeFacets || undefined}>{activeFacets || 0}</span></button>
            </div>
          </div>
          {menu === "views" && (
            <FloatingMenu anchorSel='[data-wo-menu="views"]' onClose={closeMenu} width={240}>
              <button onClick={() => { closeMenu(); saveView(); }} className="w-full flex items-center gap-2 px-2 py-1.5 rounded-lg hover:bg-slate-50 focus:bg-slate-50 outline-none text-primary text-xs font-semibold"><M n="add" c="text-sm" />Save current view</button>
              <div className="border-t border-slate-100 my-1" />
              {views.length === 0 && <EmptyState size="inline" className="px-2" title="No saved views yet." />}
              {views.map((v) => (
                <div key={v.id} className="group flex items-center gap-1 rounded-lg hover:bg-slate-50 focus-within:bg-slate-50">
                  <button onClick={() => applyView(v)} className="flex-1 min-w-0 flex items-center gap-2 px-2 py-1.5 text-left text-xs font-medium text-ink-primary outline-none">
                    <M n="bookmark_added" c="text-sm text-ink-tertiary" /><span className="truncate">{v.name}</span>
                  </button>
                  {v.mine && <button aria-label={`Delete view ${v.name}`} title="Delete view" onClick={(e) => deleteView(v.id, e)} className="mr-1 w-6 h-6 grid place-items-center rounded-md opacity-0 group-hover:opacity-100 focus:opacity-100 focus-visible:ring-2 focus-visible:ring-primary/40 outline-none text-ink-tertiary hover:text-rose-600"><M n="delete" c="text-xs" /></button>}
                </div>
              ))}
            </FloatingMenu>
          )}
          {menu === "filter" && (
            <FloatingMenu anchorSel='[data-wo-menu="filter"]' onClose={closeMenu} width={256}>
              <div className="p-1.5 space-y-3">
                <div className="flex items-center justify-between"><span className="text-xs font-semibold text-ink-tertiary">Filter work orders</span>{activeFacets ? <button onClick={() => { setFAssignee(""); setFPriority(""); setFScheduled(""); setFCustomer(""); }} className="text-xs font-semibold text-primary">Clear</button> : null}</div>
                <label className="block space-y-1"><span className="text-xs font-semibold text-ink-secondary">Technician</span>
                  <TeklySelect value={fAssignee} onChange={(e) => setFAssignee(e.target.value)} className="glass-input h-9 w-full rounded-xl px-3 text-sm"><option value="">Any</option><option value="__none">Unassigned</option>{assignees.map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}</TeklySelect></label>
                {fAssignee && fAssignee !== "__none" && (
                  <JobLabelsButton pick={{ assignedToId: fAssignee }} label="Print QR labels for all their open jobs" className="text-xs font-semibold text-primary hover:underline text-left" />
                )}
                <label className="block space-y-1"><span className="text-xs font-semibold text-ink-secondary">Priority</span>
                  <TeklySelect value={fPriority} onChange={(e) => setFPriority(e.target.value)} className="glass-input h-9 w-full rounded-xl px-3 text-sm"><option value="">Any</option><option value="0">Normal</option><option value="1">High</option><option value="2">Urgent</option><option value="urgent">High or urgent</option></TeklySelect></label>
                {view !== "scheduler" && <label className="block space-y-1"><span className="text-xs font-semibold text-ink-secondary">Scheduling</span>
                  <TeklySelect value={fScheduled} onChange={(e) => setFScheduled(e.target.value as "" | "yes" | "no")} className="glass-input h-9 w-full rounded-xl px-3 text-sm"><option value="">Any</option><option value="yes">Scheduled</option><option value="no">Unscheduled</option></TeklySelect></label>}
                {view !== "scheduler" && <label className="block space-y-1"><span className="text-xs font-semibold text-ink-secondary">Customer</span>
                  <TeklySelect value={fCustomer} onChange={(e) => setFCustomer(e.target.value as "" | "__none")} className="glass-input h-9 w-full rounded-xl px-3 text-sm"><option value="">Any</option><option value="__none">No customer</option></TeklySelect></label>}
              </div>
            </FloatingMenu>
          )}
          {/* Status chips. The scheduler shows every scheduled job in its date range, so there they stay
              in place but greyed out: the list below never jumps up or down when the view changes. */}
          <div className={`flex flex-wrap items-center gap-2 pt-3.5 text-xs border-t border-slate-100 ${view === "scheduler" ? "opacity-40 select-none" : ""}`}>
            {[{ id: "__all", k: null as string | null, name: "All", n: countAll }, ...statuses.map((s) => { const k = s.key || norm(s.name); return { id: s.id, k, name: s.name || k, n: countFor(k) }; })].map((c) => {
              const on = filter === c.k;
              return (
                <button key={c.id} onClick={() => setFilter(c.k)} aria-pressed={on} disabled={view === "scheduler"}
                  className={`hit44 px-3 min-h-8 py-1 rounded-xl text-xs inline-flex items-center gap-1.5 transition-colors ${on ? "font-medium bg-primary/10 text-primary ring-1 ring-inset ring-primary/20" : "font-medium bg-white text-ink-secondary ring-1 ring-inset ring-slate-200 hover:bg-slate-50 hover:text-ink-primary"}`}>
                  {c.name}{" "}<span className={`tabular-nums ${on ? "text-primary/70" : "text-ink-tertiary"}`}>{c.n}</span>
                </button>
              );
            })}
          </div>
        </div>

        {menu === "bulk-status" && (
          <FloatingMenu anchorSel={bulkAnchor("bulk-status")} onClose={closeMenu} width={220}>
            <div className="px-2 py-1 text-xs font-semibold text-ink-tertiary">Set status to</div>
            {statuses.map((st) => <button key={st.id} onClick={() => pickStatus(st.key || norm(st.name), st.name || st.key || "")} className="w-full flex items-center gap-2 px-2 py-1.5 rounded-lg hover:bg-slate-50 focus:bg-slate-50 outline-none text-left text-xs font-medium text-ink-primary">{pill(st.key, st, true)}</button>)}
          </FloatingMenu>
        )}
        {menu === "bulk-assign" && canAssign && (
          <FloatingMenu anchorSel={bulkAnchor("bulk-assign")} onClose={closeMenu} width={220}>
            <div className="px-2 py-1 text-xs font-semibold text-ink-tertiary">Assign to</div>
            {!emps && <div className="px-2 py-1.5 text-xs text-ink-tertiary">Loading…</div>}
            {(emps || []).map((e) => <button key={e.id} onClick={() => { closeMenu(); setBulk({ action: "assign", value: e.id, title: `Assign to ${e.name}` }); }} className="w-full flex items-center gap-2 px-2 py-1.5 rounded-lg hover:bg-slate-50 focus:bg-slate-50 outline-none text-left text-xs font-medium text-ink-primary"><Avatar name={e.name} size={20} />{e.name}</button>)}
            <div className="border-t border-slate-100 my-1" />
            <button onClick={() => { closeMenu(); setBulk({ action: "assign", value: "", title: "Remove the technician" }); }} className="w-full flex items-center gap-2 px-2 py-1.5 rounded-lg hover:bg-slate-50 focus:bg-slate-50 outline-none text-left text-xs font-medium text-ink-secondary">Nobody (unassign)</button>
          </FloatingMenu>
        )}
        {menu === "bulk-priority" && canPriority && (
          <FloatingMenu anchorSel={bulkAnchor("bulk-priority")} onClose={closeMenu} width={200}>
            {([["0", "Normal"], ["1", "High"], ["2", "Urgent, same day"]] as const).map(([v, l]) => (
              <button key={v} onClick={() => { closeMenu(); setBulk({ action: "set_priority", value: v, title: `Set priority to ${l}` }); }} className="w-full flex items-center gap-2 px-2 py-1.5 rounded-lg hover:bg-slate-50 focus:bg-slate-50 outline-none text-left text-xs font-medium text-ink-primary">{l}</button>
            ))}
          </FloatingMenu>
        )}
        {rowAt && <span data-wo-menu="row" aria-hidden="true" className="fixed w-px h-px" style={{ left: rowAt.x, top: rowAt.y }} />}
        {rowAt && menu === "row" && (
          <FloatingMenu key={`${rowAt.x}-${rowAt.y}`} anchorSel='[data-wo-menu="row"]' onClose={closeMenu} width={208}>
            <div className="px-2 py-1 text-xs font-semibold text-ink-tertiary">{sel.size} selected</div>
            <button onClick={() => setMenu("bulk-status")} className={rowItem}><M n="flag" c="text-sm text-ink-tertiary" />Change status</button>
            {canAssign && <button onClick={() => { setMenu("bulk-assign"); loadEmps(); }} className={rowItem}><M n="engineering" c="text-sm text-ink-tertiary" />Assign</button>}
            {canPriority && <button onClick={() => setMenu("bulk-priority")} className={rowItem}><M n="priority_high" c="text-sm text-ink-tertiary" />Priority</button>}
            <button onClick={() => { closeMenu(); printReceipts(rows.filter((o) => sel.has(o.id)), (o) => stOf(o)?.name); }} className={rowItem}><M n="print" c="text-sm text-ink-tertiary" />Print receipts</button>
            {canArchive && <button onClick={() => { closeMenu(); setBulk(archiveReq()); }} className={rowItem}><M n="archive" c="text-sm text-ink-tertiary" />Archive</button>}
            <div className="border-t border-slate-100 my-1" />
            <button onClick={() => { closeMenu(); setSel(new Set()); }} className={rowItem}><M n="close" c="text-sm text-ink-tertiary" />Clear selection</button>
          </FloatingMenu>
        )}
        {menu === "bulk-more" && (
          <FloatingMenu anchorSel='[data-wo-menu="bulk-more"]' onClose={closeMenu} width={248}>
            {canInvoice && <button onClick={() => { closeMenu(); setBulk({ action: "group_invoice", title: "One invoice per customer" }); }} className="w-full flex flex-col items-start px-2 py-1.5 rounded-lg hover:bg-slate-50 focus:bg-slate-50 outline-none text-left text-xs font-medium text-ink-primary">
              One invoice per customer
            </button>}
            <button disabled className="w-full flex flex-col items-start px-2 py-1.5 rounded-lg outline-none text-left text-xs font-medium text-ink-disabled cursor-not-allowed">
              Restore<span className="text-xs font-normal text-ink-tertiary">These aren't archived. Open Archived to restore work orders.</span>
            </button>
            <div className="border-t border-slate-100 my-1" />
            <button onClick={() => { closeMenu(); printReceipts(rows.filter((o) => sel.has(o.id)), (o) => stOf(o)?.name); }} className="w-full px-2 py-1.5 rounded-lg hover:bg-slate-50 focus:bg-slate-50 outline-none text-left text-xs font-medium text-ink-primary">Print receipts</button>
            <div className="px-1"><JobLabelsButton pick={{ orderIds: [...sel] }} label="Print QR labels" className="w-full text-left px-1 py-1.5 rounded-lg text-xs font-medium text-ink-primary hover:bg-slate-50" /></div>
          </FloatingMenu>
        )}
        {bulk && <BulkPreview ids={[...sel]} req={bulk} labelOf={orderLabel} onClose={() => setBulk(null)} onDone={bulkDone} />}
        {undoRun && <UndoBar key={undoRun.runId} run={undoRun} onClose={() => setUndoRun(null)} onUndone={refetch} />}

        {/* Table */}
        {view === "table" && (
        <div className="bg-white rounded-2xl border border-slate-200/90 shadow-clay-card overflow-hidden">
          {/* Phones: one card per order instead of the wide table. */}
          <ul className="sm:hidden divide-y divide-slate-100" aria-label="Work orders">
            {err && <li className="p-4 text-xs text-status-overdue-ink">Couldn't load the work orders. {err}</li>}
            {!orders && !err && <li className="p-4 text-xs text-ink-tertiary">Loading orders…</li>}
            {orders && rows.length === 0 && <li>{emptyState}</li>}
            {pageRows.map((o) => (
              <li key={o.id}>
                <button onClick={() => setOpen(o)} className={`w-full text-left px-4 py-3 flex flex-col gap-1 hover:bg-slate-50/80 ${sel.has(o.id) ? "bg-primary/5" : ""}`}>
                  <span className="flex items-center gap-2">
                    <span className="font-medium tabular-nums text-primary text-xs whitespace-nowrap">{o.order_number || o.id}</span>
                    {!!(o.client_msg_unread) && <span role="img" className="w-1.5 h-1.5 rounded-full bg-primary" aria-label="Unread customer message" />}
                    <span className="ml-auto">{pill(o.status, stOf(o))}</span>
                  </span>
                  <span className="flex items-baseline gap-2">
                    <span className={`text-sm truncate ${o.client?.name ? "font-semibold text-ink-primary" : "text-ink-secondary"}`}>{o.client?.name || NO_CUSTOMER}</span>
                    <span className="ml-auto tabular-nums font-semibold text-ink-primary text-xs">{money(o.total)}</span>
                  </span>
                  <span className="text-xs text-ink-secondary truncate">{[deviceName(o.device), o.assigned_to?.name].filter((x) => x && x !== "—").join(" · ")}</span>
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
              loading={!orders}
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
          {orders && <TableCount total={total} noun="work orders" />}
          {orders && rows.length > 0 && <Pager total={total} page={Math.min(woPage, woPages)} pageSize={WO_PAGE_SIZE} onPage={setWoPage} noun="work orders" />}
        </div>
        )}

        {view === "board" && (
          <BoardView statuses={statuses} rows={rows} countFor={countFor} norm={norm} onOpen={setOpen} onStatusChange={moveTo} canMove={can("can_edit_tickets")}
            tags={(o) => (flags[o.id]?.stalled || arrived[o.id]) ? <>{stalledTag(o.id)}<PartArrivedTag parts={arrived[o.id]} /></> : null} />
        )}

        {view === "scheduler" && (
          <SchedulerView allOrders={all} filters={{ q: dq, assignee: fAssignee, priority: fPriority }} stOf={stOf} onOpen={setOpen} onRefetch={refetch} refreshKey={tick}
            onCreate={can("can_create_tickets") ? (pf) => { setCreatePrefill(pf); setCreate("order"); } : undefined} />
        )}
      </div>

      {open && <WODrawer key={open.id} order={open} onClose={() => setOpen(null)} onChanged={refetch} />}
      {create && <CreateOrderDrawer isEstimate={create === "estimate"} prefillAssignee={createPrefill?.assigneeId} prefillScheduledFor={createPrefill?.scheduledFor} onClose={() => { setCreate(null); setCreatePrefill(null); }} onCreated={refetch} />}
      {archived !== null && (
        <Drawer title="Archived work orders" label="Archived work orders" onClose={() => setArchived(null)} size="md" z={50} flush>
            <div className="p-4 text-xs">
              {archived === "loading" && <p className="text-ink-tertiary p-4">Loading…</p>}
              {Array.isArray(archived) && archived.length === 0 && <p className="text-ink-tertiary p-4">No archived work orders.</p>}
              {Array.isArray(archived) && archived.length > 0 && (
                <div className="bg-white rounded-2xl border border-slate-200/90 shadow-sm overflow-hidden divide-y divide-slate-100">
                  {archived.map((o) => (
                    <div key={o.id} className="px-4 py-2.5 flex items-center gap-3">
                      <span className="font-medium tabular-nums text-ink-primary">{o.order_number || o.id?.slice(0, 8)}</span>
                      <span className="flex-1 text-ink-secondary truncate">{[o.client, o.archive_reason].filter(Boolean).join(" · ")}</span>
                      <span className="text-ink-tertiary capitalize">{stOf(o)?.name || (o.status || "").replace(/_/g, " ")}</span>
                      {canArchive && <button onClick={() => restoreOne(o.id)} className="hit44 flex items-center gap-1 px-2.5 min-h-8 py-1 rounded-xl text-xs font-semibold text-primary border border-primary/30 hover:bg-primary/10"><M n="restore" c="text-sm" />Restore</button>}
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
