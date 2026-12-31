import { clockChanged, startJob } from "../../lib/jobClock";
import { askCancelReason, droppedStatus } from "../../lib/cancelReason";
import TeklySelect from "../../components/TeklySelect";
import { buttonClass } from "../../components/Button";
import Drawer from "../../components/Drawer";
import { PlanBanner } from "../memberships/WOPlan";
import RecommendationsPanel from "./RecommendationsPanel";
import ProfitLine from "./ProfitLine";
import { DeferredWork, MarginNote, ReadyWhy, ServiceDue, TogetherChips } from "../../components/sense/Sense";
import PartsPOPanel from "./PartsPOPanel";
import { PartArrivedBanner, usePartArrival } from "./PartArrived";
import { humanize } from "../../lib/humanize";
import { useEffect, useMemo, useRef, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import Section, { sectionCard } from "../../components/Section";
import ActivityPanel, { newActivityDraft, unsavedActivity } from "./ActivityPanel";
import { newDraft, useDraft, type Draft } from "../../lib/draft";
import BillingTab from "./BillingTab";
import { JobSummary, ShareWithCustomer } from "./JobExtras";
import { Choice, Fact, SheetLine, SheetSection, TAG, Value } from "./jobSheet";
import { standing, type Activity } from "./activity";
import ControlButton, { controlClass } from "../../components/ControlButton";
import { useMedia } from "../../hooks/useMedia";
import { fmtAt, fmtWall, useShopTz } from "../../lib/shopTime";
import SignaturePad from "../../components/SignaturePad";
import SendMenu, { type SendWay } from "../../components/SendMenu";
import { flashDelivery, type Delivery, type Flash, type Tone } from "../../lib/delivery";
import PhotoAnnotator from "./PhotoAnnotator";
import TagChips from "../../components/TagChips";
import { M } from "../../components/Shell";
import Tabs from "../../components/Tabs";
import EmptyState from "../../components/EmptyState";
import DateField from "../../components/DateField";
import FloatingMenu from "../../components/FloatingMenu";
import PrintMenu from "./PrintMenu";
import { autoPrintIfClosed } from "../../lib/autoPrint";
import { Order, deviceName, money } from "./types";
import SuggestedTechs from "./SuggestedTechs";
import { Avatar, dueText } from "./look";
import { api, idempotencyKey, openAuthedDoc } from "../../api/client";
import { dataUrlMime, fileForUpload } from "../../lib/media";
import { confirmDialog, alertDialog, promptDialog } from "../../lib/dialog";
import AuthedImage from "../../components/AuthedImage";
import ClientDrawer from "./ClientDrawer";
import CustomerBox from "../../components/CustomerBox";
import { contactsServer } from "../../components/customerBox/server";
import { jobCustomer } from "./jobCustomer";
import AssetDrawer from "./AssetDrawer";
import { useMe, hasFeature } from "../../context/Me";
import CatalogPicker, { type CatalogItem } from "../../components/CatalogPicker";
import StatusControl, { type FullStatus } from "../../components/StatusControl";
import { escapeHtml, printHtmlInFrame } from "../../lib/safeHtml";
import JobCardFields from "../../components/JobCardFields";
import LineQtyEditor from "./LineQtyEditor";
import KitGroupHeader from "./KitGroupHeader";
import EstimateTerms, { startRevision } from "./EstimateTerms";
import JobTasks from "./JobTasks";
import { groupKitLines } from "../../lib/kitGroups";
import { binsChanged, chosen, fitPicks, heldAt, pickedQty, pickProblem, type BinPick, type BinStockRow, type HeldBin } from "../../lib/stockBins";
import { useBinsEnabled } from "../../hooks/useBins";
import BinPicker from "../../components/BinPicker";
import UnitSerials from "../../components/UnitSerials";
import { loadFailed, saveFailed } from "../../lib/notice";
import { clickable } from "../../lib/clickable";
import { jobTypeLabel, type WOTypeRef } from "./jobType";
import { Badge } from "../../components/Card";
import TeamNotes from "../../components/TeamNotes";
import SourceField, { describeSource } from "../../components/SourceField";
import { hueText } from "../../lib/tint";
import { rememberJob } from "../../lib/recentJob";
import { isStaleOrder, patchOrderHeader, rememberOrderVersion } from "./orderVersion";

type Emp = { id: string; name: string; in_managers?: boolean; in_assignees?: boolean };
type Line = { id: string; kind?: string; line_type?: string; description?: string; qty?: number; unit_price?: number; discount?: number; discount_type?: string; technician_id?: string | null; work_share?: number; booked_hours?: number; co_technicians?: { employee_id: string; share: number }[]; total?: number; in_stock?: boolean; order_item_id?: string | null; bins?: string[];
  bundle_group_id?: string | null; bundle_name?: string | null; bundle_print_mode?: string | null; bundle_price_locked?: number | null; bundle_qty?: number | null };
type Detail = Order & {
  complaint?: string; tech_notes?: string; conclusion?: string;   // diagnosis ("Manager notes") is no longer shown here: team notes replaced it
  warranty_until?: string | null; due_at?: string | null;
  client_held_here?: number; client_credit_free?: number;   // QA L6: the client's credit this open job holds; what's free
  manager?: { id?: string; name?: string } | null;
  assigned_to?: { id?: string; name?: string } | null;
  client?: { id?: string; name?: string; phone?: string | null; email?: string | null; balance?: number; watch_out?: string | null } | null;
  job_paid?: number | null;  // paid on this job, less what went back; null for a role that can't see prices
  checklists_pending?: boolean;
  job_due?: number | null;   // still to pay on this job; null for an estimate or a role that can't see prices
  device?: { id?: string; brand?: string; model?: string; serial?: string; imei?: string; asset_type?: string; color?: string; watch_out?: string | null; has_passcode?: boolean } | null;
  signature?: string | null; is_estimate?: boolean;
  intake_photos?: { id: string; url: string; marked_id?: string; marked_url?: string }[];
  lines?: Line[];
};
type Timing = {
  status: string; elapsed_min: number; typical_min: number | null; typical_p80_min: number | null;
  sample_n: number; stalled: boolean; over_by_min: number | null;
  predicted_ready_at: string | null; confidence: "none" | "low" | "high"; is_terminal: boolean;
};
type Tab = "general" | "services" | "checklists" | "invoices" | "activity";

// House button and input looks, shared across the drawer.
const btnPrimary = controlClass("main", false, "max-sm:h-11");
const btnSecondary = controlClass("plain", false, "max-sm:h-11");
const btnGhost = "hit44 h-[34px] px-3 rounded-md text-sm font-medium text-ink-secondary hover:bg-slate-100 transition-colors";
const houseInput = "glass-input h-9 rounded-xl px-3 text-sm";
const menuRow = "w-full flex items-center gap-2.5 px-2.5 py-2 rounded-lg text-left hover:bg-slate-50";
const SHEET = "px-7 max-sm:px-4";   // the drawer's own sides
const TOUCH = "max-sm:h-11";
const PRIORITY_LABEL = ["Normal", "High", "Urgent, same day"];
const plural = (n: number, one: string) => `${n} ${one}${n === 1 ? "" : "s"}`;
const personName = (p: { id?: string; name?: string } | null | undefined, emps: Emp[]) =>
  p?.name || (p?.id && emps.find((e) => e.id === p.id)?.name) || "Unassigned";

// View-only header status: the same pill as StatusControl, as plain text (no menu, no chevron).
function StatusPill({ statuses, currentKey }: { statuses: FullStatus[]; currentKey?: string }) {
  const cur = statuses.find((s) => s.key === currentKey);
  const col = cur?.color || "#64748b";
  return (
    <span className={`${TAG} border`} style={{ background: `${col}1f`, borderColor: `${col}59`, color: hueText(col) }}>
      {cur?.name || currentKey || "—"}
    </span>
  );
}

// View-only tags: the job's tags as chips, with no add or remove. Nothing at all when it has none.
function ReadOnlyTags({ orderId }: { orderId: string }) {
  const [tags, setTags] = useState<{ id: string; name: string; color?: string }[]>([]);
  useEffect(() => {
    api.get<{ items: { id: string; name: string; color?: string }[] }>(`/tags/for?entity_type=order&entity_id=${orderId}`)
      .then((r) => setTags(r.items || [])).catch(() => setTags([]));
  }, [orderId]);
  if (!tags.length) return null;
  return (
    <div className="flex flex-wrap items-center gap-1.5">
      {tags.map((t) => (
        <span key={t.id} className={`${TAG} text-white`} style={{ backgroundColor: t.color || "#64748b" }}>{t.name}</span>
      ))}
    </div>
  );
}
const fmtDur = (min?: number | null) => {
  if (min == null) return "";
  if (min < 60) return `${Math.round(min)} min`;
  const h = Math.floor(min / 60), m = Math.round(min % 60);
  return m ? `${h}h ${m}m` : `${h}h`;
};

export default function WODrawer({ order, onClose, onChanged }: { order: Order; onClose: () => void; onChanged?: () => void }) {
  const { can, me } = useMe();
  const nav = useNavigate();
  const [tab, setTab] = useState<Tab>("general");
  const [sub, setSub] = useState<null | "client" | "asset">(null);
  const customerJob = useMemo(() => jobCustomer(order.id), [order.id]);
  const [customerWide, setCustomerWide] = useState(false);
  const [customerFocus, setCustomerFocus] = useState(0);
  // The Activity beside the job lists it again each time something here is saved.
  const [activityKey, setActivityKey] = useState(0);
  const bump = () => setActivityKey((k) => k + 1);
  const wide = useMedia("(min-width: 1024px)");   // room for the Activity beside the job; below it is a tab
  const phone = useMedia("(max-width: 639px)");
  const tz = useShopTz();
  const [extra, setExtra] = useState<null | "summary" | "share">(null);
  const [d, setD] = useState<Detail>(order as Detail);
  // Quick add (Tasks) offers the job you just looked at as a one-tap link: remember it here.
  const devName = [d.device?.brand, d.device?.model].filter(Boolean).join(" ") || null;
  useEffect(() => {
    rememberJob(me?.id, { id: d.id, number: d.order_number || null, client: d.client?.name || null, device: devName });
  }, [me?.id, d.id, d.order_number, d.client?.name, devName]);
  const [statuses, setStatuses] = useState<FullStatus[]>([]);
  // Edits that only save on an explicit button (notes, watch-outs) register here while
  // unsaved, so "Save and close" can save them and a plain close can warn first.
  const pending = useRef(new Map<string, () => Promise<boolean>>());
  const setPending = (key: string, save: (() => Promise<boolean>) | null) => { if (save) pending.current.set(key, save); else pending.current.delete(key); };
  // What is being typed on this job, kept here so a tab change, a fold or a narrower window never loses it.
  const [drafts] = useState(() => ({ activity: newActivityDraft(), team: newDraft({ text: "" }), bench: newDraft<BenchDraft>({}) }));
  // Bench notes saved while another tab is open: once the job holds the typed words, nothing is unsaved.
  useEffect(() => {
    const typed = drafts.bench.get();
    const left = { tech: typed.tech === (d.tech_notes || "") ? undefined : typed.tech, concl: typed.concl === (d.conclusion || "") ? undefined : typed.concl };
    if (left.tech !== typed.tech || left.concl !== typed.concl) drafts.bench.set(left);
    if (left.tech === undefined && left.concl === undefined) setPending("notes", null);
  }, [drafts, d.tech_notes, d.conclusion]);
  const [saving, setSaving] = useState(false);
  const [emps, setEmps] = useState<Emp[]>([]);
  const [timing, setTiming] = useState<Timing | null>(null);
  const [toast, setToast] = useState<{ m: string; tone?: Tone } | null>(null);
  const toastTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const [labor, setLabor] = useState<any>(null);   // 144v: who's timing this WO, per person + line
  const loadLabor = () => api.get<any>(`/orders/${order.id}/labor`).then(setLabor).catch(() => setLabor(null));
  useEffect(() => { loadLabor(); /* eslint-disable-next-line */ }, [order.id]);
  // 144y/144as — procure the parts this WO needs: raise a PO for the shortfall, and/or
  // reserve on-hand stock for the job. Gated to staff with inventory access.
  const canBuy = can("can_manage_inventory") && hasFeature(me, "purchase_orders");   // POs are Pro
  const [partsOpen, setPartsOpen] = useState(false);   // ADR-144po: the ⋯ → Parts & purchase orders panel
  const [menuOpen, setMenuOpen] = useState(false);
  // The ⋯ menu closes on any click outside it (the tab bar sits above the click-catcher) and on Escape.
  const menuRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!menuOpen) return;
    // Clicks inside a sub-menu opened from it (Auto-print's picker renders in a portal) don't count as outside.
    const onDown = (e: MouseEvent) => {
      const t = e.target as Element;
      if (!menuRef.current?.contains(t) && !t.closest?.('[role="menu"]')) setMenuOpen(false);
    };
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") { e.stopPropagation(); setMenuOpen(false); } };
    document.addEventListener("mousedown", onDown);
    document.addEventListener("keydown", onKey);
    return () => { document.removeEventListener("mousedown", onDown); document.removeEventListener("keydown", onKey); };
  }, [menuOpen]);
  const [watchEditing, setWatchEditing] = useState(false);   // the watch-out editor in the alert area
  // A warning (e.g. "saved, but not sent: set up text messages") stays up longer than a plain "Saved".
  const flash: Flash = (m, tone) => {
    setToast({ m, tone });
    if (toastTimer.current) clearTimeout(toastTimer.current);
    toastTimer.current = setTimeout(() => setToast(null), tone ? 6000 : 2200);
  };

  // WO-03: the job's version (updated_at) comes with every load; header saves send it back.
  const fetchJob = () => api.get<Detail>(`/orders/${order.id}`)
    .then((x) => { rememberOrderVersion(order.id, (x as any)?.updated_at); setD(x); return x; }).catch((e) => { loadFailed("the job")(e); return undefined; });
  const reload = () => { bump(); return fetchJob(); };
  // A header save refused because someone else saved the job first (409 stale_order): say so, and
  // show their version. Returns true when it handled the error.
  const staleReload = (e: any) => { if (!isStaleOrder(e)) return false; flash(e.message, "warn"); void reload(); return true; };
  useEffect(() => { void fetchJob(); }, [order.id]);
  // 144bl Comeback Shield: flag a device that's back soon after a prior visit (gated by role).
  const [comeback, setComeback] = useState<{ is_comeback?: boolean; count?: number; days_since?: number | null; prior_order_number?: string } | null>(null);
  useEffect(() => { if (can("can_view_comeback_alerts")) api.get<any>(`/orders/${order.id}/comeback`).then(setComeback).catch(() => setComeback(null)); /* eslint-disable-next-line */ }, [order.id]);
  const [incomingPo, setIncomingPo] = useState<{ po_number?: string; status?: string; expected_at?: string | null; parts: { part: string; outstanding: number }[] }[]>([]);
  const loadIncomingPo = () => api.get<any>(`/orders/${order.id}/incoming-po`).then((r) => setIncomingPo(r.items || [])).catch(loadFailed("incoming parts orders"));
  useEffect(() => { loadIncomingPo(); /* eslint-disable-next-line */ }, [order.id]);
  const isEst = !!d.is_estimate;
  useEffect(() => {
    const rt = isEst ? "estimate" : "work_order";
    api.get<any>(`/statuses?record_type=${rt}`).then((r) => setStatuses(r.items || r || [])).catch(loadFailed("statuses"));
  }, [order.id, isEst]);
  useEffect(() => { api.get<Timing>(`/orders/${order.id}/timing`).then(setTiming).catch(() => setTiming(null)); }, [order.id, d.status]);
  useEffect(() => { api.get<any>("/staff/employees").then((r) => setEmps(r.items || r || [])).catch(loadFailed("the staff list")); }, []);
  const [woTypes, setWoTypes] = useState<WOTypeRef[] | null>(null);
  useEffect(() => { api.get<any>("/forms/types").then((r) => setWoTypes(r.items || [])).catch((e) => { setWoTypes([]); loadFailed("job types")(e); }); }, []);

  // B11: a status that needs something first (a comment, or payment) asks for it right here,
  // under the header, instead of failing with a message the drawer gave no way to fix.
  const [gate, setGate] = useState<null | { key: string; name: string; reason?: string; kind: "comment" | "unpaid"; message?: string; canOverride?: boolean; noCustomer?: boolean }>(null);
  const [gateText, setGateText] = useState("");
  // QA 18 Dec 2026 (M7): a status set to "Ask for payment" opens the Invoices tab's take-payment
  // window when money is owed, as the mobile app prompts. Cleared once the tab has asked.
  const [askPay, setAskPay] = useState(false);
  useEffect(() => { if (tab !== "invoices") setAskPay(false); }, [tab]);   // left the tab: don't ask later
  async function changeStatus(key: string, extra: { reason?: string; comment?: string; allow_unpaid?: boolean } = {}) {
    let reason: string | null = extra.reason ?? null;
    if (reason === null) { const ds = droppedStatus(statuses as any[], key); if (ds) { reason = await askCancelReason(ds.name); if (reason === null) return; } }
    const target = statuses.find((s) => s.key === key);
    const name = target?.name || key;
    if (target?.require_comment && !extra.comment && !((d as any).comments || []).length) {
      setGateText(""); setGate({ key, name, reason: reason || undefined, kind: "comment" }); return;
    }
    const prev = d.status; setD({ ...d, status: key });
    try {
      const r = await api.patch<any>(`/orders/${order.id}/status`, { status: key, reason: reason || undefined, comment: extra.comment, allow_unpaid: extra.allow_unpaid || undefined });
      rememberOrderVersion(order.id, r?.updated_at);   // N6: our own status change isn't someone else's save
      setGate(null); flash("Status updated"); void autoPrintIfClosed(order.id, r); onChanged?.(); reload(); loadLabor();
      // Not after "Move to X unpaid": the user just chose to leave it owing.
      if (r?.triggers_payment && !(order as any).is_estimate && !extra.allow_unpaid) {
        if (can("can_view_invoices_tab") && can("can_take_payments")) { setTab("invoices"); setAskPay(true); }
        else if ((d as any).payment_due) flash(`${name} asks for payment. Ask someone who takes payments to take it.`);
      }
    } catch (e: any) {
      setD({ ...d, status: prev });
      let detail: any = null; try { detail = JSON.parse(e?.body || "null")?.detail; } catch { /* not JSON */ }
      if (e?.status === 409 && detail?.code === "comment_required") { setGateText(""); setGate({ key, name, reason: reason || undefined, kind: "comment" }); return; }
      // Nobody to owe it: no way past, even for a manager. The gate offers the customer card instead.
      if (e?.status === 409 && detail?.code === "unpaid_no_customer") { setGate({ key, name, reason: reason || undefined, kind: "unpaid", message: detail.message, noCustomer: true }); return; }
      if (e?.status === 409 && detail?.code === "unpaid") { setGate({ key, name, reason: reason || undefined, kind: "unpaid", message: detail.message, canOverride: !!detail.can_override }); return; }
      // The server says why in a sentence ("WO-12 still has $40 to pay…"): show it as it is.
      flash(e.message || "Couldn't change the status");
    }
  }
  async function continueLinked() {
    const why = await promptDialog(`Start a new job that carries on from ${d.order_number}? It keeps the customer, device and job details, and the two jobs are linked.`,
      { title: "Continue as a linked job", placeholder: "What needs doing this time (optional)", defaultValue: "" });
    if (why === null) return;
    try {
      const r = await api.post<{ id: string; order_number: string }>(`/orders/${order.id}/continue`, { complaint: why.trim() || undefined });
      flash(`Job ${r.order_number} created`); onChanged?.(); nav(`/orders?open=${r.id}`);
    } catch (e: any) { flash(e.message || "That didn't save. Try again."); }
  }
  async function saveNotes(tech_notes: string, conclusion: string) {
    try { await patchOrderHeader(order.id, `/orders/${order.id}/notes`, { tech_notes, conclusion }); setD((p) => ({ ...p, tech_notes, conclusion })); flash("Notes saved"); bump(); return true; }
    catch (e: any) { if (!staleReload(e)) flash(e.message || "That didn't save. Try again."); return false; }
  }
  // Copies the customer's tracking link; staff open it from the "Open" link beside it (a real
  // new-tab link), so the staff tab never turns into the customer page.
  const passcodeChanged = (has: boolean) => setD((p) => (p.device ? { ...p, device: { ...p.device, has_passcode: has } } : p));
  async function copyTrackingLink() {
    try {
      // idempotent: returns the existing public token or mints one
      const r = await api.post<{ token: string; path: string }>(`/orders/${order.id}/public-link`, {});
      setD((p) => ({ ...p, public_token: r.token } as any));
      const url = `${window.location.origin}/track/${r.token}`;
      try { await navigator.clipboard.writeText(url); flash(estOpen ? "Link copied. The customer can approve from it." : "Tracking link copied"); }
      catch { flash("Couldn't copy. Use Open to see the link."); }
      if (estOpen) { await reload(); onChanged?.(); }      // sharing an estimate moves a draft to Sent
    } catch (e: any) { flash(e.message || "That didn't save. Try again."); }
  }
  // I6 — send the estimate (tracking link, plus the PDF by email). The server says whether it
  // really went out; we show that sentence, never a blanket "sent".
  // Not the customer's to answer yet: a draft nobody shared, or a new version since they were given one.
  // Sending it, copying its link or printing it shares it.
  const estStatus = statuses.find((st) => st.key === d.status) as any;
  const estOpen = isEst && !(d as any).estimate_approved_at && !(d as any).estimate_decline_reason;
  const estShared: number | null = (d as any).estimate_shared_revision ?? null;
  const estNewer = estOpen && estShared !== null && estShared < ((d as any).estimate_revision || 1);
  const estDraft = estNewer || (estOpen && estShared === null
    && !!estStatus && ["new", "in_progress"].includes(estStatus.status_group || "") && !estStatus.shows_accept);
  const [estBusy, setEstBusy] = useState<"" | "send" | "convert" | "revise">("");
  // Printed with its link, an estimate is shared too: a draft moves to Sent.
  const estPrinted = estOpen ? async () => { await reload(); onChanged?.(); } : undefined;
  async function sendEstimate(way?: SendWay) {
    setEstBusy("send");
    try {
      const r = await api.post<{ ok: boolean; delivery?: Delivery }>(`/orders/${order.id}/send-estimate`, { channel: way || "auto" });
      flashDelivery(flash, r?.delivery, "Estimate saved on the job");
      await reload(); onChanged?.();      // a sent estimate moves to Sent
    } catch (e: any) { flash(e.message || "Couldn't send the estimate", "warn"); }
    finally { setEstBusy(""); }
  }
  // E1/E4 — an approved estimate becomes the work order (parts come out of stock).
  async function convertEstimate() {
    const e = d as any, who = (d.client as any)?.name || "The customer";
    const [title, why] = e.estimate_approved_at ? ["Convert to work order", ""]
      : e.estimate_decline_reason ? ["The customer declined this estimate", `${who} declined it${typeof e.estimate_decline_reason === "string" ? `: "${e.estimate_decline_reason}"` : ""}. `]
      : ["The customer hasn't approved this estimate", estDraft ? `It hasn't been sent to ${who === "The customer" ? "the customer" : who} yet. ` : `${who} hasn't answered yet. `];
    if (!(await confirmDialog(`${why}Turn this estimate into a work order${why ? " anyway" : ""}? Parts will be taken from stock.`, { title, confirmLabel: why ? "Convert anyway" : "Convert" }))) return;
    setEstBusy("convert");
    try {
      const r = await api.post<{ ok: boolean; order_id?: string }>(`/orders/${order.id}/convert`, {});
      flash("Now a work order");
      onChanged?.();
      if (r?.order_id && r.order_id !== order.id) { onClose(); nav(`/orders?open=${r.order_id}`); }
      else await reload();
    } catch (e: any) { flash(e.message || "Couldn't convert the estimate", "warn"); }
    finally { setEstBusy(""); }
  }
  // E5 — a new version of the estimate: the old one goes to the history, the customer can answer again.
  async function newRevision() {
    setEstBusy("revise");
    try {
      const n = await startRevision(order.id);
      if (n != null) { flash(`Revision ${n} started. Change the estimate, then send it.`); await reload(); onChanged?.(); }
    } catch (e: any) { flash(e.message || "Couldn't start a new revision", "warn"); }
    finally { setEstBusy(""); }
  }
  // J6 — the job's type and priority are real pickers now (the type list is woTypes, loaded above).
  async function changeType(typeId: string) {
    if (!typeId || typeId === (d as any).type_id) return;
    try {
      const r = await patchOrderHeader<{ status: string; remapped_to?: string | null }>(order.id, `/orders/${order.id}/type`, { type_id: typeId });
      flash(r.remapped_to ? "Job type changed, and the status moved to its starting status" : "Job type changed");
      await reload(); onChanged?.();
    } catch (e: any) { if (!staleReload(e)) flash(e.message || "Couldn't change the job type", "warn"); }
  }
  async function changePriority(p: number) {
    const prev = d.priority;
    setD({ ...d, priority: p });
    try { await patchOrderHeader(order.id, `/orders/${order.id}/priority`, { priority: p }); flash("Priority updated"); bump(); onChanged?.(); }
    catch (e: any) { setD((x) => ({ ...x, priority: prev })); if (!staleReload(e)) flash(e.message || "Couldn't change the priority", "warn"); }
  }
  // J1 — customer signs on the shop's screen (e.g. at pick-up).
  const [sigOpen, setSigOpen] = useState(false);
  const [sigBusy, setSigBusy] = useState(false);
  async function saveSignature(signature: string, note: string) {
    setSigBusy(true);
    try {
      await api.post(`/orders/${order.id}/signature`, { signature, note: note || undefined });
      setSigOpen(false); flash("Signature saved"); await reload(); onChanged?.();
    } catch (e: any) { flash(e.message || "Couldn't save the signature", "warn"); }
    finally { setSigBusy(false); }
  }
  // Save and close never touches the status (that's the status menu in the header):
  // it commits fields that save when you leave them, saves pending notes/warnings, then closes.
  // A half-written note or message is never saved or sent by closing: only its own button does that.
  async function leaveDrafts(alsoChanges = false) {
    const wrote = unsavedActivity(drafts.activity);
    const team = !!drafts.team.get().text.trim();
    const note = wrote === "note" || team, unsaved = team || alsoChanges;
    if (!wrote && !note && !alsoChanges) return true;
    const [title, text, confirmLabel] = wrote && drafts.activity.get().busy
      ? wrote === "message"
        ? ["Message still sending", `Your message to the customer is still being sent${unsaved ? ", and you have changes that aren't saved yet" : ""}. If you close now, you won't see whether it reached them.`, "Close now"]
        : ["Note still saving", `Your note is still being saved${unsaved ? ", and you have other changes that aren't saved yet" : ""}. If you close now, you won't see whether it was saved.`, "Close now"]
      : wrote === "message"
      ? ["Message not sent", `Your message to the customer hasn't been sent${note || alsoChanges ? ", and you have changes that aren't saved yet" : ""}. Close without sending it?`, "Close without sending"]
      : ["Unsaved changes", alsoChanges ? "You have changes that aren't saved yet. Close without saving them?" : "Your note isn't saved yet. Close without saving it?", "Close without saving"];
    return confirmDialog(text, { title, confirmLabel });
  }
  async function saveAndClose() {
    (document.activeElement as HTMLElement | null)?.blur?.();
    if (!(await leaveDrafts())) return;
    setSaving(true);
    try {
      for (const save of [...pending.current.values()]) if (!(await save())) return;   // stay open on a failed save
      onChanged?.(); onClose();
    } finally { setSaving(false); }
  }
  async function tryClose() {
    if (await leaveDrafts(pending.current.size > 0)) onClose();
  }
  async function del() {
    // Archiving refunds any payments taken on the job, so say so before asking for the reason.
    const reason = await promptDialog(`Any payments on ${woNum} are refunded. You can find it later under Archived.`,
      { title: `Archive ${woNum}?`, confirmLabel: "Archive and refund", placeholder: "Customer cancelled" });
    if (!reason) return;
    try { await api.post(`/orders/${order.id}/archive`, { reason, refund: true }); onChanged?.(); onClose(); }
    catch (e: any) { flash(`Couldn't archive ${woNum}. ${e.message || "Try again."}`); }
  }
  async function reassign(field: "assigned_to_id" | "manager_id", id: string) {
    try {
      await patchOrderHeader(order.id, `/orders/${order.id}/assign`, { [field]: id });
      const who = emps.find((e) => e.id === id);
      setD((prev) => field === "manager_id" ? { ...prev, manager: who ? { id, name: who.name } : null } : { ...prev, assigned_to: who ? { id, name: who.name } : null } as any);
      flash("Reassigned"); bump(); onChanged?.();
    } catch (e: any) { if (!staleReload(e)) flash(e.message || "That didn't save. Try again."); }
  }
  async function reschedule(iso: string) {
    try { await patchOrderHeader(order.id, `/orders/${order.id}/schedule`, { scheduled_for: iso || null }); setD((p) => ({ ...p, scheduled_for: iso })); flash("Rescheduled"); bump(); onChanged?.(); }
    catch (e: any) { if (!staleReload(e)) flash(e.message || "That didn't save. Try again."); }
  }
  // Start the job/labour timer on THIS work order (any running one follows the shop's setting),
  // so the top-bar clock shows which job you're on and time is attributed here.
  async function startTimer(lineId?: string) {
    try {
      const m = await startJob({ order_id: order.id, order_line_id: lineId || null }, woNum);
      if (!m) return;
      flash(m);
      loadLabor();
    } catch (e: any) { flash(e.message || "Could not start timer"); }
  }
  const secHM = (s: number) => { const h = Math.floor((s || 0) / 3600), m = Math.floor(((s || 0) % 3600) / 60); return h ? `${h}h ${m}m` : `${m}m`; };
  async function stopEntry(empId: string) {
    // one person can have two lines of this job running
    const mine = (labor?.entries || []).filter((e: any) => e.employee_id === empId && e.running);
    if (!mine.length) return;
    try { for (const e of mine) await api.post(`/timeclock/entries/${e.id}/stop`, {}); flash("Timer stopped"); clockChanged(); loadLabor(); }
    catch (e: any) { flash(e.message || "Couldn't stop timer"); }
  }
  // 144au — job timer rollup for the header pill + Services-tab per-line clock-in.
  const byEmp = labor?.by_employee || [];
  const timerRunning = byEmp.some((b: any) => b.running);
  const timerTotalSec = byEmp.reduce((n: number, b: any) => n + (b.total_seconds || 0), 0);
  async function stopAllTimers() {
    for (const b of byEmp.filter((x: any) => x.running)) await stopEntry(b.employee_id);
  }
  async function printWO() {
    const css = `body{font-family:Inter,system-ui,sans-serif;margin:0;color:#14213f}.s{padding:22px;page-break-after:always}.s:last-child{page-break-after:auto}h1{font-size:16px;margin:0 0 4px}.k{font-size:10px;font-weight:800;text-transform:uppercase;color:#9aa7c4;letter-spacing:.05em;margin-top:12px}.v{font-size:14px;font-weight:600}.n{font-size:22px;font-weight:800;font-family:monospace}hr{border:none;border-top:1px dashed #c9d3ea;margin:12px 0}.b{margin-top:12px}.b svg{max-width:100%;height:auto}`;
    const head = `<h1>${escapeHtml(me?.org_name || "Tekly")}</h1>`;   // the shop's own name on its stickers
    const client = `<div class="k">Customer</div><div class="v">${escapeHtml(c.name || "Walk-in")} ${c.phone ? "· " + escapeHtml(c.phone) : ""}</div>`;
    // Several items per job: one bench sticker per item, so each tool on the shelf carries its own.
    let items: JobItem[] = [];
    try { const r = await api.get<any>(`/orders/${order.id}/items`); if (r.enabled) items = r.items || []; } catch { /* print the job sticker */ }
    // QA 21 Dec 2026 (L5): the status printed as its raw key ("in repair") and empty fields as "—".
    // The status prints by its name; a field with nothing in it is left out. The job's barcode goes
    // at the foot, so scanning the sticker on the shelf opens the job.
    const field = (label: string, value?: string | null) => value ? `<div class="k">${escapeHtml(label)}</div><div class="v">${escapeHtml(value)}</div>` : "";
    const statusName = statuses.find((st) => st.key === d.status)?.name || (d.status || "").replace(/_/g, " ");
    let code = "";
    try { const b = await api.get<{ svg: string }>(`/documents/order-barcode/${encodeURIComponent(order.id)}`); code = b?.svg ? `<div class="b">${b.svg}</div>` : ""; } catch { /* print it without */ }
    const stickers = items.length > 1
      ? items.map((it, i) => `<div class="s">${head}<div class="n">${escapeHtml(woNum)}-${i + 1}</div><div class="v">Item ${i + 1} of ${items.length}</div><hr/>
          ${client}
          <div class="k">Item</div><div class="v">${escapeHtml(itemName(it))}${it.asset?.serial ? " · SN " + escapeHtml(it.asset.serial) : ""}</div>
          ${field("Problem", it.complaint || (it.is_primary ? d.complaint : ""))}
          ${it.collected_at ? field("Collected", "Yes") : ""}${code}</div>`).join("")
      : `<div class="s">${head}<div class="v" style="font-family:monospace">${escapeHtml(woNum)}</div><hr/>
      ${client}
      ${field(dev.asset_label || "Device", hasDevice ? devTitle + (dev.serial ? " · SN " + dev.serial : "") : "")}
      ${field("Status", statusName)}
      ${field("Complaint", d.complaint)}
      ${field("Total", money(d.total))}${code}</div>`;
    // Hidden sandboxed frame instead of a pop-up window, so pop-up blockers can't stop it.
    printHtmlInFrame(`<html><head><title>${escapeHtml(woNum)}</title><style>${css}</style></head><body>${stickers}</body></html>`);
  }

  // A kit can print as one line for the customer; a customer can always ask for every item.
  const hasKit = (d.lines || []).some((l) => l.bundle_group_id);
  async function printItemised() {
    try {
      const t = await api.get<any>("/documents/templates");
      const want = isEst ? "estimate" : "work_order";
      const tpls = (t?.items || []).filter((x: any) => x.doc_type === want);
      const tpl = tpls.find((x: any) => x.is_default) || tpls[0];
      if (!tpl) { flash("Add a work order template first (Settings → Documents)"); return; }
      const r = await api.get<any>(`/documents/render/${order.id}/${tpl.id}?itemised=true`);
      if (r?.html) printHtmlInFrame(r.html);
      await estPrinted?.();
    } catch (e: any) { flash(e.message || "Could not print the itemised copy"); }
  }

  const woNum = d.order_number || order.order_number || order.id;
  const urgent = (d.priority ?? 0) >= 1;
  const c = d.client || {}; const dev = d.device || {};
  const hasDevice = !!dev.id;
  const devTitle = deviceName(d.device) !== "—" ? deviceName(d.device) : (dev.asset_label || "Device");
  const isClosed = !!statuses.find((st) => st.key === d.status && ["closed", "dropped"].includes(st.status_group || ""));
  const due = dueText(d.due_at, !isClosed);
  // Reopening a closed job needs "Edit the closed ticket" (server: orders.py _is_closed — a closed
  // group or terminal status). Grey the status menu up front instead of refusing after the click.
  const closedForEdit = !!statuses.find((st) => st.key === d.status && (st.status_group === "closed" || st.is_terminal));
  const closedLock = closedForEdit && !can("can_edit_closed_ticket") ? "You can't change a closed job" : undefined;
  // Checklists follow their own rights, so the job's lock reaches that tab as the reason it can't change.
  const checklistLock = statuses.find((st) => st.key === d.status)?.locks_edits ? "This status locks the job. Move the job to another status to change its checklists."
    : closedLock ? "This job is closed. Your role can't change a closed job." : undefined;
  // The tab's amber dot comes with the job; the list behind the drawer reloads only when it flips.
  const checklistsChanged = async () => {
    const was = !!d.checklists_pending;
    const now = await reload();
    if (now && !!now.checklists_pending !== was) onChanged?.();
  };
  // A role without "Edit work orders" sees a view-only drawer: edit controls are hidden, not greyed
  // (Dec 22 rule), and every value reads as plain text. Roles that can edit see no change.
  const viewOnly = !can("can_edit_tickets");
  // Same rule as the server (orders.py _guard_editable), so nothing looks clickable and is then refused.
  const closedToMe = (isClosed || closedForEdit) && !can("can_edit_closed_ticket");
  const statusLock = !!statuses.find((st) => st.key === d.status)?.locks_edits;
  const linesLock = closedToMe ? "This job is closed. Your role can't change a closed job."
    : viewOnly ? "Your role can view this job but not change it."
    : statusLock ? "This status locks the job. Change the status to edit it." : undefined;
  const canOpenClient = !!c.id && can("can_view_client_info");
  const infoHidden = !!(d as any).client_info_hidden || !can("can_view_client_info");
  const seeMoney = can("can_view_item_prices");
  // What is due on THIS job comes first: the customer's own balance can read "nothing owed" while
  // this job still has money to take. With nothing due here, the account wording stays as it was.
  const moneyLine = (() => {
    if (infoHidden) return null;
    const jobDue = Number((d as any).job_due) || 0;
    if (jobDue > 0.004) return <span data-testid="client-balance" className="font-medium text-rose-700">{money(jobDue)} due on this job</span>;
    if (!c.id) return null;
    const bal = Number(c.balance) || 0;
    if (!seeMoney || c.balance == null) return null;   // the server sends no amounts to a role that can't see prices
    if (bal > 0.004) return <span data-testid="client-balance" className="font-medium text-rose-700">Owes {money(bal)}</span>;
    const credit = bal < 0 ? -bal : 0;
    // job_due is withheld from a role that can't see prices; payment_due still says money is owed here.
    if (credit <= 0.004) return (d as any).payment_due ? null : <span data-testid="client-balance" className="font-medium text-emerald-700">Nothing owed</span>;
    // QA L6: money taken on an open job sits on the customer's account until the job is billed at
    // close, so a reopened, paid job read "Credit ₹7,328". Split it into what this job prepaid,
    // what other open jobs hold, and credit that's really free.
    const r2 = (n: number) => Math.round(n * 100) / 100;
    const free = d.client_credit_free == null ? credit : Math.min(Math.max(d.client_credit_free, 0), credit);
    const held = r2(credit - free);
    const here = !isClosed ? r2(Math.min(held, Math.max(Number(d.client_held_here) || 0, 0))) : 0;
    const elsewhere = r2(held - here);
    const parts = [here > 0.004 && `Prepaid ${money(here)} on this job`, elsewhere > 0.004 && `${money(elsewhere)} on other open jobs`,
      free > 0.004 && `Credit ${money(free)}`].filter(Boolean) as string[];
    return <span data-testid="client-balance" className="font-medium text-emerald-700 text-right">{parts.join(" · ")}</span>;
  })();
  const canOpenAsset = can("can_view_asset_info");
  const canArchive = can("can_delete_orders") || can("can_delete_tickets");
  const showTiming = !!timing && !timing.is_terminal && (timing.stalled || timing.typical_min != null || !!timing.predicted_ready_at);
  const hasWatch = watchEditing || !!(d.device?.watch_out || d.client?.watch_out);
  // P3-05: the job's part came in while it was waiting. Re-checked when the status changes (moving on clears it).
  const arrival = usePartArrival(order.id, d.status);
  const hasArrival = !!arrival.data?.alert;

  // Each tab says in one line what is in it. Amber: a required check is still undone, or a finished job still owes.
  const checks = useChecklists(order.id, activityKey);
  const checkTotal = checks?.reduce((n, x) => n + x.total, 0) ?? 0;
  const checkDone = checks?.reduce((n, x) => n + x.done, 0) ?? 0;
  const lineCount = (d.lines || []).length;
  const onOrder = incomingPo.reduce((n, p) => n + p.parts.length, 0);
  const paidHere = d.job_paid ?? null;
  const owedNow = !!(d as any).payment_due;
  // Who has the last word with the customer, for the Activity tab's line. The panel beside the job says it itself.
  const [turn, setTurn] = useState<string | undefined>();
  useEffect(() => {
    if (wide) return;
    let live = true;
    api.get<Activity>(`/orders/${order.id}/activity?limit=1`)
      .then((r) => { if (live) setTurn(r?.waiting ? standing(r.waiting, r.customer?.first_name || null, tz).head : undefined); })
      .catch(() => { /* the tab shows no line */ });
    return () => { live = false; };
  }, [order.id, wide, activityKey, tz]);
  const ALL_TABS: { id: Tab; label: string; sub?: string; warn?: string }[] = [
    { id: "general", label: "Details", sub: !c.id ? "No customer yet" : wide ? "Customer, asset, notes" : "Customer, asset" },
    { id: "services", label: "Work & parts", sub: lineCount ? `${plural(lineCount, "item")}${onOrder ? `, ${onOrder} on order` : ""}` : "Nothing yet" },
    { id: "checklists", label: "Checklists", sub: checks === null ? undefined : checkTotal ? `${checkDone} of ${checkTotal} done` : checks.length ? plural(checks.length, "checklist") : "None yet", warn: d.checklists_pending ? "a required check isn't done" : undefined },
    { id: "invoices", label: "Billing", warn: owedNow ? "still to pay" : undefined, sub: owedNow && Number(d.job_due) > 0.004 ? `${money(d.job_due || 0)} due`
      : paidHere === null ? (owedNow ? "Still to pay" : undefined) : paidHere > 0.004 ? `${money(paidHere)} paid` : "Nothing paid yet" },
    ...(wide ? [] : [{ id: "activity" as Tab, label: "Activity", sub: turn }]),
  ];
  const TABS = ALL_TABS.filter((t) => t.id !== "invoices" || can("can_view_invoices_tab"));
  const shown: Tab = tab === "activity" && wide ? "general" : tab;   // beside the job there is no Activity tab

  // Another tab starts at its top. On a phone that is just under the tabs, not back up at the facts.
  const bodyRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const body = bodyRef.current, scroller = body?.parentElement;
    if (!body || !scroller) return;
    const bar = phone ? body.previousElementSibling as HTMLElement | null : null;
    scroller.scrollTop = bar ? Math.min(scroller.scrollTop, body.offsetTop - scroller.offsetTop - bar.offsetHeight) : 0;
  }, [shown, phone]);
  // What a status asks for opens at the top; on a phone the job may be scrolled past it.
  useEffect(() => { if (gate && bodyRef.current?.parentElement) bodyRef.current.parentElement.scrollTop = 0; }, [gate]);
  // The facts, the alerts and the tabs. They stay put above the job on a computer; on a phone, where they
  // would take most of the screen, they scroll with it and only the tabs stay at the top.
  const lead = (
    <>
          <div className={`grid shrink-0 gap-x-5 gap-y-4 bg-white py-5 max-sm:grid-cols-2 sm:grid-cols-[112px_1.1fr_1.1fr_1fr] ${SHEET}`}>
            {seeMoney
              ? <Fact first label="Total"><span className="text-lg font-semibold tabular-nums">{money(d.total)}</span></Fact>
              : <Fact first label="Time so far"><span className="text-lg font-semibold tabular-nums">{timerTotalSec > 0 ? secHM(timerTotalSec) : "None"}</span></Fact>}
            <Fact label="Technician">
              {d.assigned_to?.id && <Avatar name={personName(d.assigned_to, emps)} personId={d.assigned_to.id} size={22} />}
              {viewOnly ? <span className={`truncate ${d.assigned_to?.id ? "" : "font-normal text-ink-tertiary"}`}>{personName(d.assigned_to, emps)}</span> : (
                <Choice strong={!!d.assigned_to?.id} empty={!d.assigned_to?.id} label="Technician" value={d.assigned_to?.id || ""} onChange={(id) => reassign("assigned_to_id", id)}>
                  {empOptions(emps, d.assigned_to, "in_assignees")}
                </Choice>)}
            </Fact>
            <Fact label="Booked for">
              {viewOnly ? <span className={d.scheduled_for ? "truncate" : "font-normal text-ink-tertiary"}>{d.scheduled_for ? fmtWall(d.scheduled_for) : "Not booked"}</span>
                : <DateField plain mode="datetime" label="Booked for" value={d.scheduled_for ? d.scheduled_for.slice(0, 16) : ""} onChange={(v) => reschedule(v)} />}
            </Fact>
            <Fact label={due?.[1] ? <>Due <span className="font-medium text-rose-700">{due[0].replace(/^Due /, "")}</span></> : "Due"}>
              <span title={due?.[0]} className={`truncate ${due?.[1] ? "text-rose-700" : d.due_at ? "" : "font-normal text-ink-tertiary"}`}>{d.due_at ? fmtWall(d.due_at) : "No due date"}</span>
            </Fact>
          </div>
        {/* Alerts: one area above the tabs, holding only the alerts this job has right now. */}
        {(gate || showTiming || comeback?.is_comeback || hasWatch || hasArrival) && (
          <div className={`form-sheet shrink-0 space-y-2 bg-white pb-4 ${SHEET}`}>
            {gate && (
              <div role="region" aria-label={gate.kind === "comment" ? "Comment needed" : "Still to pay"}
                className={`rounded-md border px-3.5 py-3 ${gate.kind === "unpaid" ? "bg-amber-50 border-amber-200" : "bg-slate-50 border-slate-200"}`}>
                {gate.kind === "comment" ? (
                  <form onSubmit={(e) => { e.preventDefault(); if (gateText.trim()) changeStatus(gate.key, { reason: gate.reason, comment: gateText.trim() }); }} className="space-y-2">
                    <p className="text-label font-medium text-ink-primary">Moving to {gate.name} needs a comment on the job.</p>
                    <textarea autoFocus value={gateText} onChange={(e) => setGateText(e.target.value)} rows={2} aria-label="Comment"
                      placeholder="What was done, or what the customer agreed to" className="glass-input block w-full" />
                    <div className="flex items-center gap-2">
                      <button type="submit" disabled={!gateText.trim()} className={btnPrimary}>Add comment and move to {gate.name}</button>
                      <button type="button" onClick={() => setGate(null)} className={btnGhost}>Cancel</button>
                    </div>
                  </form>
                ) : (
                  <div className="space-y-2">
                    <p className="text-label font-medium text-amber-900">{gate.message}</p>
                    <div className="flex flex-wrap items-center gap-2">
                      {gate.noCustomer && !viewOnly && <button type="button" onClick={() => { setGate(null); setTab("general"); setCustomerFocus((n) => n + 1); }} className={btnPrimary}>Add customer</button>}
                      {can("can_view_invoices_tab") && <button type="button" onClick={() => { setGate(null); setTab("invoices"); }} className={gate.noCustomer && !viewOnly ? btnSecondary : btnPrimary}>Take payment</button>}
                      {gate.canOverride && !gate.noCustomer && <button type="button" onClick={() => changeStatus(gate.key, { reason: gate.reason, allow_unpaid: true })}
                        className={btnSecondary}>Move to {gate.name} unpaid</button>}
                      <button type="button" onClick={() => setGate(null)} className={btnGhost}>Cancel</button>
                    </div>
                  </div>
                )}
              </div>
            )}

            {hasArrival && arrival.data && <PartArrivedBanner data={arrival.data} readOnly={viewOnly} onFlash={flash} onDone={() => { arrival.reload(); reload(); onChanged?.(); }} />}

            {/* Cycle time — predicted ready + stall detection (Feature 2) */}
            {showTiming && timing && (
              <div className={`flex flex-wrap items-center gap-x-4 gap-y-1 text-label ${timing.stalled ? "rounded-md border border-rose-200 bg-rose-50 px-3.5 py-2" : ""}`}>
                {timing.stalled ? (
                  <span className="flex items-center gap-1.5 font-semibold text-rose-800">
                    <M n="timer" c="text-sm" />Running long
                    <span className="font-medium text-rose-700">· {fmtDur(timing.elapsed_min)} in this status{timing.typical_min ? ` vs about ${fmtDur(timing.typical_min)} usually` : ""}</span>
                  </span>
                ) : timing.typical_min ? (
                  <span className="flex items-center gap-1.5 text-ink-secondary">
                    <M n="insights" c="text-sm text-ink-tertiary" />
                    <span className="font-semibold text-ink-primary">{fmtDur(timing.elapsed_min)}</span> in this status
                    <span className="text-ink-tertiary">· usually about {fmtDur(timing.typical_min)}</span>
                  </span>
                ) : (
                  <span className="flex items-center gap-1.5 text-ink-tertiary"><M n="insights" c="text-sm" />{fmtDur(timing.elapsed_min)} in this status</span>
                )}
                {timing.predicted_ready_at && (
                  <span className="ml-auto flex items-center gap-1.5 text-ink-secondary">
                    <M n="event_available" c="text-sm text-emerald-600" />
                    Est. ready <span className="font-semibold text-ink-primary">{fmtAt(timing.predicted_ready_at, tz)}</span>
                    {timing.confidence === "low" && <span className="text-ink-tertiary" title={`Based on ${timing.sample_n} past job(s)`}>· rough</span>}
                    <ReadyWhy sampleN={timing.sample_n} typicalMin={timing.typical_min} fmt={fmtDur} />
                  </span>
                )}
              </div>
            )}

            {comeback?.is_comeback && (
              <div className="rounded-md border border-amber-200 bg-amber-50 px-3.5 py-2 flex items-start gap-2 text-label text-amber-900">
                <M n="replay" c="shrink-0 text-sm mt-px text-amber-700" />
                <span><b className="font-semibold">Possible comeback.</b> This device was here {comeback.days_since != null ? `${comeback.days_since} day${comeback.days_since === 1 ? "" : "s"} ago` : "recently"} ({comeback.prior_order_number}){comeback.count && comeback.count > 1 ? ` · ${comeback.count} visits in 45 days` : ""}. Check the earlier fix before promising.</span>
              </div>
            )}
            <WatchOutBanner readOnly={viewOnly} device={d.device} client={d.client} editing={watchEditing} setEditing={setWatchEditing}
              onChanged={reload} onFlash={flash} onPending={(f) => setPending("watchout", f)} />
          </div>
        )}

        {/* I6/E1 — an estimate's own actions: send it to the customer, or turn it into the job */}
        {isEst && !viewOnly && (
          <div className={`flex shrink-0 flex-wrap items-center gap-2.5 bg-white pb-4 ${SHEET}`}>
            <SendMenu sheet label="Send estimate" busy={estBusy === "send"} onSend={sendEstimate} />
            <button type="button" onClick={convertEstimate} disabled={!!estBusy}
              className={btnSecondary}>
              <M n="build" c="text-base text-ink-tertiary" />{estBusy === "convert" ? "Converting…" : "Convert to work order"}
            </button>
            <button type="button" onClick={newRevision} disabled={!!estBusy}
              className={btnSecondary}>
              <M n="edit_note" c="text-base text-ink-tertiary" />{estBusy === "revise" ? "Starting…" : "New revision"}
            </button>
            <span className="w-full text-label text-ink-tertiary">{(d as any).estimate_approved_at ? "The customer approved this estimate."
              : (d as any).estimate_decline_reason ? "The customer declined this estimate."
              : estNewer ? `Revision ${(d as any).estimate_revision} not sent yet. The customer can approve it once you send it or copy its link.`
              : estDraft ? "Not sent yet. The customer can approve it once you send it or copy its link."
              : "The customer can approve it from their tracking link."}</span>
          </div>
        )}
        {isEst && !viewOnly && <EstimateTerms orderId={order.id} d={d as any} onChanged={() => { reload(); onChanged?.(); }} onFlash={flash} />}

        {/* Tabs */}
        <div className={phone ? "sticky top-0 z-10 bg-white px-4 pt-3" : "shrink-0 px-7"}>
          <Tabs look="underline" label="Work order sections" value={shown} onChange={setTab} tabs={TABS} />
        </div>
    </>
  );

  return (
    <>
    <Drawer label={`Work order ${d.order_number || ""}`.trim()} onClose={tryClose} size="form" z={40} flush
      aside={wide ? <ActivityPanel orderId={order.id} layout="rail" draft={drafts.activity} refreshKey={activityKey} onChanged={() => { void fetchJob(); }} /> : undefined}
      header={<>

        {/* A thin edge in the job's own status colour (from Settings) says where it stands at a glance;
            the status name stays in the header too, so colour is never the only signal. */}
        <div aria-hidden="true" className="h-[3px] shrink-0" style={{ background: statuses.find((st) => st.key === d.status)?.color || "#64748b" }} />
        <header className={`relative z-20 shrink-0 bg-white pt-5 ${SHEET}`}>
          <div className="flex items-start justify-between gap-3 max-sm:flex-wrap max-sm:items-center max-sm:gap-y-2.5">
          <div className="flex min-w-0 flex-wrap items-center gap-x-2.5 gap-y-2 max-sm:contents">
            <h2 className="whitespace-nowrap text-[22px] font-semibold leading-8 tracking-tight tabular-nums text-ink-primary">{woNum}</h2>
            <div className="flex min-w-0 flex-wrap items-center gap-2 max-sm:order-last max-sm:w-full">
              {viewOnly ? <StatusPill statuses={statuses} currentKey={d.status} /> : (
                <StatusControl look="tag" statuses={statuses} currentKey={d.status} elapsedMin={timing?.elapsed_min}
                  isEstimate={isEst} onChange={changeStatus} closedLock={closedLock} />
              )}
              {urgent && <span className={`${TAG} bg-rose-100 text-rose-800`}>{(d.priority ?? 0) >= 2 ? "Urgent" : "High priority"}</span>}
              {!!(d as any).estimate_approved_at && <span className={`${TAG} bg-emerald-50 text-emerald-700`}><M n="check" c="text-sm" />Customer approved</span>}
              {!viewOnly && incomingPo.length > 0 && (
                <button type="button" onClick={() => setPartsOpen(true)} title={incomingPo.map((p) => `${p.po_number}: ${p.parts.map((x) => `${x.part} ×${x.outstanding}`).join(", ")}`).join("\n")}
                  className={`hit44 ${TAG} bg-amber-50 text-amber-800 hover:bg-amber-100`}>Waiting on parts</button>
              )}
              {viewOnly ? <ReadOnlyTags orderId={order.id} /> : <TagChips look="tag" entityType="order" entityId={order.id} />}
            </div>
          </div>
          <div className="flex shrink-0 items-center gap-2.5 max-sm:ml-auto">
            {/* The job timer: reachable on every tab. */}
            {!viewOnly && !isEst && hasFeature(me, "time_clock") && (timerRunning ? (
              <ControlButton onClick={stopAllTimers} title="Stop the job timer" aria-label={`Stop the job timer, ${secHM(timerTotalSec)}`} className={TOUCH} icon={<span className="h-1.5 w-1.5 rounded-full bg-emerald-500" />}>
                <span className="tabular-nums">{secHM(timerTotalSec)}</span><M n="stop" c="text-base text-ink-tertiary" /></ControlButton>
            ) : (
              <ControlButton onClick={() => startTimer()} title="Start the job timer" className={TOUCH} icon={<M n="play_arrow" c="text-base text-ink-tertiary" />}>
                Timer{timerTotalSec > 0 && <span className="font-normal tabular-nums text-ink-tertiary max-sm:hidden">{secHM(timerTotalSec)}</span>}</ControlButton>
            ))}
            <div ref={menuRef} className="relative">
              <button aria-label="More actions" aria-haspopup="menu" aria-expanded={menuOpen} onClick={() => setMenuOpen((v) => !v)}
                className={controlClass("plain", false, "w-[34px] !px-0 max-sm:h-11 max-sm:w-11")} title="More actions"><M n="more_horiz" c="text-base text-ink-secondary" /></button>
              {menuOpen && (<>
                <div className="fixed inset-0 z-30" aria-hidden="true" onClick={() => setMenuOpen(false)} />
                <div role="menu" className="absolute right-0 top-full mt-1 z-40 w-72 max-h-[70vh] overflow-y-auto rounded-lg border border-slate-200 bg-white p-1.5 shadow-menu">
                  {!viewOnly && hasFeature(me, "inventory") && <button role="menuitem" type="button" onClick={() => { setMenuOpen(false); setPartsOpen(true); }} className={menuRow}>
                    <M n="local_shipping" c="text-base text-ink-tertiary" />
                    <span className="flex-1 min-w-0">
                      <span className="block text-sm text-ink-primary">Parts &amp; purchase orders</span>
                      <span className="block text-xs text-ink-tertiary">{incomingPo.length ? `${incomingPo.length} on order` : "Order or hold parts for this job"}</span>
                    </span>
                  </button>}
                  {!viewOnly && !(order as any).is_estimate && can("can_create_tickets") && (
                    <button role="menuitem" type="button" onClick={() => { setMenuOpen(false); continueLinked(); }} className={menuRow}>
                      <M n="redo" c="text-base text-ink-tertiary" />
                      <span className="flex-1 min-w-0">
                        <span className="block text-sm text-ink-primary">Continue as a linked job</span>
                        <span className="block text-xs text-ink-tertiary">A new job for the same customer and device</span>
                      </span>
                    </button>
                  )}
                  {!viewOnly && (d.device?.id || d.client?.id) && (
                    <button role="menuitem" type="button" onClick={() => { setMenuOpen(false); setWatchEditing(true); }} className={menuRow}>
                      <M n="warning" c="text-base text-ink-tertiary" />
                      <span className="text-sm text-ink-primary">{d.device?.watch_out || d.client?.watch_out ? "Edit watch-outs" : "Add watch-out"}</span>
                    </button>
                  )}
                  {!viewOnly && <div className="my-1 border-t border-slate-100" />}
                  <button role="menuitem" type="button" onClick={() => { setMenuOpen(false); setExtra("summary"); }} className={menuRow}>
                    <M n="summarize" c="text-base text-ink-tertiary" /><span className="text-sm text-ink-primary">Summarize this job</span>
                  </button>
                  {!viewOnly && <button role="menuitem" type="button" onClick={() => { setMenuOpen(false); setExtra("share"); }} className={menuRow}>
                    <M n="visibility" c="text-base text-ink-tertiary" />
                    <span className="flex-1 min-w-0">
                      <span className="block text-sm text-ink-primary">Share with the customer</span>
                      <span className="block text-xs text-ink-tertiary">A note, photo or file on their tracking page</span>
                    </span>
                  </button>}
                  <button role="menuitem" type="button" onClick={() => { setMenuOpen(false); navigator.clipboard?.writeText(`${window.location.origin}/orders?open=${order.id}`).then(() => flash("Staff link copied")).catch(saveFailed("copy the link")); }} className={menuRow}>
                    <M n="link" c="text-base text-ink-tertiary" />
                    <span className="flex-1 min-w-0">
                      <span className="block text-sm text-ink-primary">Copy staff link</span>
                      <span className="block text-xs text-ink-tertiary">Opens this job for your team</span>
                    </span>
                  </button>
                  {/* Copying the tracking link can create or rotate the public link on the server: an edit. */}
                  {!viewOnly && <button role="menuitem" type="button" onClick={() => { setMenuOpen(false); copyTrackingLink(); }} className={menuRow}>
                    <M n="link" c="text-base text-ink-tertiary" />
                    <span className="flex-1 min-w-0">
                      <span className="block text-sm text-ink-primary">Copy customer tracking link</span>
                      <span className="block text-xs text-ink-tertiary">The status page the customer sees</span>
                    </span>
                  </button>}
                  {(d as any).public_token && (
                    <a role="menuitem" href={`/track/${(d as any).public_token}`} target="_blank" rel="noopener noreferrer" onClick={() => setMenuOpen(false)} className={menuRow}>
                      <M n="open_in_new" c="text-base text-ink-tertiary" /><span className="text-sm text-ink-primary">Open tracking page</span>
                    </a>
                  )}
                  {(!viewOnly || canArchive) && <div className="my-1 border-t border-slate-100" />}
                  {canArchive && <button role="menuitem" type="button" onClick={() => { setMenuOpen(false); del(); }} className={`${menuRow} text-rose-600 hover:!bg-rose-50`}>
                    <M n="delete" c="text-base" /><span className="text-sm font-medium">Archive</span>
                  </button>}
                </div>
              </>)}
            </div>
            <button type="button" aria-label="Close" onClick={tryClose} className="hit44 -mr-1.5 grid h-[34px] w-[34px] place-items-center rounded-md text-ink-tertiary transition-colors hover:bg-slate-100 hover:text-ink-primary max-sm:h-11 max-sm:w-11" title="Close"><M n="close" c="text-xl" /></button>
          </div>
          </div>
        </header>
        {partsOpen && <PartsPOPanel orderId={order.id} lines={(d.lines || []) as any[]} canBuy={canBuy} isEstimate={isEst}
          onClose={() => setPartsOpen(false)} onChanged={() => { loadIncomingPo(); reload(); }} />}
        {!phone && lead}
      </>}
      footer={<>
        {/* Footer: save and close first, on the left (the drawer convention); print and signature on the right.
            View-only: Close takes the first place on the left. */}
          <div className="flex items-center gap-2.5">
            {!viewOnly && <button onClick={saveAndClose} disabled={saving} className={btnPrimary}><M n="check" c="text-base" />{saving ? "Saving…" : "Save and close"}</button>}
            <button onClick={tryClose} className={btnSecondary}>Close</button>
          </div>
          <div className="flex flex-wrap items-center gap-2.5 sm:ml-auto">
            <PrintMenu key={order.id} orderId={order.id} status={d.status} canInvoices={!!me && can("can_view_invoices") && can("can_view_invoices_tab")} onSticker={printWO}
              onItemised={hasKit && can("can_print_itemised_copy") ? printItemised : undefined} itemisedType={isEst ? "estimate" : "work_order"}
              onPrinted={estPrinted}
              autoPrint={isEst ? undefined : { canChange: can("can_manage_settings") }} onError={flash} />
            {!viewOnly && <button onClick={() => setSigOpen(true)} className={btnSecondary}><M n="draw" c="text-base text-ink-tertiary" />{d.signature ? "Sign again" : "Customer signature"}</button>}
          </div>
      </>}>
        {phone && lead}
        <div ref={bodyRef} className={`form-sheet min-h-full ${SHEET} ${shown === "activity" ? "" : "pb-6 pt-6"}`}>
          {shown === "general" && (<>
            <div className={`grid items-start gap-6 max-sm:gap-4 ${customerWide ? "" : "sm:grid-cols-2"}`}>
              <CustomerBox frame="card" customer={c.id ? { id: String(c.id), name: c.name || "Customer", phone: c.phone, email: c.email } : null}
                canEdit={!viewOnly} canCreate={can("can_create_clients")} infoHidden={infoHidden} server={contactsServer} job={customerJob}
                onChanged={async (_c, how) => { await reload(); onChanged?.(); flash(how.added ? "Customer added" : "Customer changed"); }}
                onStale={async () => { await reload(); }} onOpenContact={canOpenClient ? () => setSub("client") : undefined}
                onOpen={{ billing: can("can_view_invoices_tab") ? () => setTab("invoices") : undefined, work: () => setTab("services") }}
                money={moneyLine} onWide={setCustomerWide} focusSignal={customerFocus} />
              {!customerWide && (
                <section aria-label="Asset" className="min-w-0 rounded-lg bg-white p-4 shadow-control">
                  <div className="flex items-start justify-between gap-3">
                    <h3 className="text-label text-ink-tertiary">Asset</h3>
                    {hasDevice && canOpenAsset && <button type="button" onClick={() => setSub("asset")} aria-label="Open asset" title="Open asset" className="hit44 -mr-1 -mt-1 grid h-7 w-7 place-items-center rounded text-ink-tertiary hover:bg-slate-100 hover:text-ink-primary"><M n="open_in_new" c="text-base" /></button>}
                  </div>
                  {hasDevice ? (<>
                    <div className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1">
                      {canOpenAsset
                        ? <button type="button" onClick={() => setSub("asset")} className="min-w-0 break-words rounded text-left text-base font-semibold text-ink-primary hover:text-primary">{devTitle}</button>
                        : <span className="min-w-0 break-words text-base font-semibold text-ink-primary">{devTitle}</span>}
                      {d.warranty_until && <span className={`${TAG} bg-emerald-50 text-emerald-700`}>Under warranty</span>}
                    </div>
                    {(dev.color || (dev.asset_type && dev.asset_type !== "Asset")) && <p className="mt-1 text-sm text-ink-secondary">{[dev.color, dev.asset_type !== "Asset" && dev.asset_type].filter(Boolean).join(", ")}</p>}
                    {dev.serial && <p className="mt-1 break-all text-sm text-ink-secondary">Serial {dev.serial}</p>}
                    {dev.imei && <p className="mt-1 break-all text-sm text-ink-secondary">IMEI {dev.imei}</p>}
                    <DevicePasscode assetId={String(dev.id)} hasPasscode={!!dev.has_passcode} readOnly={viewOnly} onFlash={flash} onChanged={passcodeChanged} />
                  </>) : (<>
                    <p className="mt-1 text-base font-semibold text-ink-primary">No device on this job</p>
                    <p className="mt-1 text-sm text-ink-secondary">Estimates and non-device jobs don't need one.</p>
                  </>)}
                </section>
              )}
            </div>

            <section className="mt-6">
              <h3 className="text-label text-ink-tertiary">What the customer reported</h3>
              <p className={`mt-1 whitespace-pre-wrap break-words ${d.complaint ? "text-base text-ink-primary" : "text-sm text-ink-tertiary"}`}>{d.complaint || "No complaint recorded yet."}</p>
            </section>
            {((d as any).written_off > 0 || !!droppedStatus(statuses as any[], d.status || "")) && (
              <p role="note" className="mt-5 text-sm leading-[22px] text-ink-secondary">
                Dropped{(d as any).cancel_reason ? `: ${(d as any).cancel_reason}` : ""}.{(d as any).nothing_done ? " Nothing was done, so nothing is owed." : (d as any).written_off > 0 ? ` ${money((d as any).written_off)} the customer didn't pay was written off. It's not a debt and not in sales.` : ""}
              </p>
            )}
            <LinkedJobs orderId={order.id} />
            <JobItems orderId={order.id} readOnly={viewOnly} onFlash={flash} onChanged={reload} />

            <SheetSection title="Job">
              <div className="grid grid-cols-2 gap-x-4 gap-y-5 sm:grid-cols-3 sm:gap-x-6">
                <Value label="Job type">
                  {!viewOnly && woTypes && woTypes.length ? (
                    <Choice label="Job type" value={(d as any).type_id || ""} empty={!(d as any).type_id} onChange={changeType}>
                      {!(d as any).type_id && <option value="">No job type</option>}
                      {woTypes.map((t) => <option key={t.id} value={t.id}>{t.name}</option>)}
                    </Choice>
                  ) : jobTypeLabel({ is_estimate: d.is_estimate, type_id: (d as any).type_id }, woTypes)}
                </Value>
                <Value label="Priority">
                  {viewOnly ? PRIORITY_LABEL[Math.min(Math.max(d.priority ?? 0, 0), 2)] : (
                    <Choice label="Priority" value={String(Math.min(d.priority ?? 0, 2))} onChange={(v) => changePriority(Number(v))}>
                      {PRIORITY_LABEL.map((label, v) => <option key={label} value={String(v)}>{label}</option>)}
                    </Choice>)}
                </Value>
                <Value label="Manager">
                  {viewOnly ? personName(d.manager, emps) : (
                    <Choice label="Manager" value={d.manager?.id || ""} empty={!d.manager?.id} onChange={(id) => reassign("manager_id", id)}>
                      {empOptions(emps, d.manager, "in_managers")}
                    </Choice>)}
                </Value>
                {viewOnly ? <Value label="Source">{(d as any).marketing?.source ? describeSource((d as any).marketing) : "—"}</Value>
                  : <SourceField plain entity="order" id={d.id} value={(d as any).marketing} onSaved={(m) => { setD({ ...d, marketing: m } as Detail); bump(); }} />}
                <Value label="Time on this job" className={byEmp.length ? "col-span-2" : ""}>
                  {byEmp.length > 0 ? (
                    <ul className="flex flex-col gap-2">
                      {byEmp.map((b: any) => (
                        <li key={b.employee_id} className="flex flex-wrap items-center gap-x-2 gap-y-1">
                          <Avatar name={b.employee_name} personId={b.employee_id} size={22} /><span>{b.employee_name}</span>
                          <span className="tabular-nums text-ink-secondary">{secHM(b.total_seconds)}{b.running ? ", running" : ""}</span>
                          {b.running && !viewOnly && <button type="button" onClick={() => stopEntry(b.employee_id)} aria-label={`Stop ${b.employee_name}'s timer`} className="hit44 rounded text-label font-medium text-rose-700 hover:underline">Stop</button>}
                        </li>
                      ))}
                    </ul>
                  ) : <span className="text-ink-tertiary">No time logged yet</span>}
                </Value>
                {!viewOnly && can("can_assign_staff") && !d.assigned_to?.id && <SuggestedTechs orderId={d.id} emps={emps} onPick={(id) => reassign("assigned_to_id", id)} />}
              </div>
              <JobCardFields sheet orderId={order.id} typeId={(d as any).type_id} value={(d as any).custom_data} onFlash={flash} readOnly={viewOnly}
                hasCode={!!dev.has_passcode} passcode={dev.id ? <DevicePasscode bare assetId={String(dev.id)} hasPasscode={!!dev.has_passcode} readOnly={viewOnly} onFlash={flash} onChanged={passcodeChanged} /> : undefined}
                onSaved={(cd) => setD({ ...d, custom_data: cd } as Detail)} onStale={() => void reload()} />
            </SheetSection>

            <SheetSection title="Notes">
              <NotesEditor readOnly={viewOnly} initTech={d.tech_notes || ""} initConcl={d.conclusion || ""} onSave={saveNotes} draft={drafts.bench} onPending={(f) => setPending("notes", f)}
                teamNotes={<TeamNotes sheet draft={drafts.team} orderId={order.id} readOnly={viewOnly} onChanged={bump} />} />
            </SheetSection>

            <div className="mt-7">
              <ChecklistLine lists={checks} canAdd={!viewOnly && !checklistLock && can("can_create_checklist")} onOpen={() => setTab("checklists")} />
              <JobTasks orderId={order.id} emps={emps} readOnly={viewOnly} onFlash={flash} />
              <IntakePhotos readOnly={viewOnly} orderId={order.id} photos={d.intake_photos} onChanged={reload} onFlash={flash} />
              {d.signature && (
                <SheetLine title="Customer signature" action={!viewOnly && <ControlButton className={TOUCH} onClick={() => setSigOpen(true)}>Sign again</ControlButton>}
                  note={<img src={d.signature} alt="Customer signature" style={{ background: "#fff" }} className="h-14 max-w-[220px] rounded border border-hairline object-contain" />} />
              )}
              <SheetLine title="Bench ticket" note="Scan it with a barcode gun to open this job."
                action={<ControlButton className={TOUCH} icon={<M n="print" c="text-base text-ink-tertiary" />} onClick={printWO}>Print sticker</ControlButton>} />
            </div>
          </>)}

          {shown === "services" && (
            <div className="space-y-4">
              <ServicesTab orderId={order.id} locationId={(d as any).location_id} deviceId={d.device?.id} lines={d.lines} total={d.total} tax={d.tax} onFlash={flash} onChanged={reload}
                labor={labor} onClockIn={viewOnly ? undefined : (lineId) => startTimer(lineId)} isEstimate={isEst} emps={emps}
                locked={!!linesLock} lockNote={linesLock} recsLocked={closedToMe || statusLock} />
              {(d as any).profit_line && <ProfitLine data={(d as any).profit_line} />}
            </div>
          )}
          {shown === "checklists" && <ChecklistsTab orderId={order.id} typeId={(d as any).type_id} deviceId={d.device?.id} viewOnly={viewOnly} lock={checklistLock} onChanged={checklistsChanged} />}
          {shown === "invoices" && can("can_view_invoices_tab") && <BillingTab takesAdvance={!isEst && !isClosed} isEstimate={isEst} askPay={askPay} onAsked={() => setAskPay(false)} onChanged={reload}
            orderId={order.id} customer={c.name} lines={d.lines} total={d.total} paid={d.job_paid} writtenOff={(d as any).written_off || 0} nothingDone={!!(d as any).nothing_done}
            deposit={(d as any).deposit_amount} currencyCode={(d as any).currency_code} fxRate={(d as any).fx_rate} currencySymbol={(d as any).currency_symbol}
            onCurrencyChange={(code, rate, symbol) => setD({ ...d, currency_code: code, fx_rate: rate, currency_symbol: symbol } as any)} onFlash={flash} />}
          {shown === "activity" && <ActivityPanel orderId={order.id} layout="tab" draft={drafts.activity} refreshKey={activityKey} onChanged={() => { void fetchJob(); }} />}
        </div>

        {toast && <div role="status" className={`absolute bottom-20 left-1/2 -translate-x-1/2 max-w-[90%] text-label font-medium px-4 py-2 rounded-md shadow-menu z-20 ${toast.tone === "warn" ? "bg-amber-50 text-amber-900 border border-amber-300 flex items-start gap-1.5" : "bg-ink-primary text-white"}`}>{toast.tone === "warn" && <M n="info" c="text-sm" />}{toast.m}</div>}
        {sigOpen && <SignaturePad busy={sigBusy} onSave={saveSignature} onClose={() => setSigOpen(false)}
          hint={d.signature ? "This replaces the signature already on the job." : "Ask the customer to sign in the box."} />}
    </Drawer>
      {extra === "summary" && <JobSummary orderId={order.id} onClose={() => setExtra(null)} />}
      {extra === "share" && <ShareWithCustomer orderId={order.id} onClose={() => setExtra(null)} onFlash={flash} onShared={() => { void reload(); }} />}

      {sub === "client" && c.id && <ClientDrawer woNum={woNum} clientId={String(c.id)} onClose={() => { setSub(null); reload(); }} onOpenAsset={() => setSub("asset")} />}
      {sub === "asset" && dev.id && <AssetDrawer woNum={woNum} assetId={String(dev.id)} onClose={() => setSub(null)} onSaved={reload} />}
    </>
  );
}

/* ---- J3 device passcode — hidden until someone allowed asks to see it (each look is logged) ---- */
export function DevicePasscode({ assetId, hasPasscode, onFlash, onChanged, readOnly = false, bare = false }: {
  assetId: string; hasPasscode: boolean; onFlash: Flash; onChanged: (has: boolean) => void;
  readOnly?: boolean;   // view-only: may still look at the passcode, can't add or change it
  bare?: boolean;       // under a field's own label: no line above it
}) {
  const [shown, setShown] = useState<string | null>(null);
  const [unreadable, setUnreadable] = useState(false);   // saved, but the server can't open it
  const [earlier, setEarlier] = useState<{ code: string; label?: string | null; job?: string | null }[]>([]);
  const [editing, setEditing] = useState(false);
  const [val, setVal] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => { setShown(null); setEditing(false); }, [assetId]);
  async function reveal() {
    setBusy(true);
    try { const r = await api.get<{ passcode: string | null; unreadable?: boolean; earlier?: typeof earlier }>(`/assets/${assetId}/passcode`); setUnreadable(!!r?.unreadable); setShown(r?.passcode ?? ""); setEarlier(r?.earlier || []); }
    catch (e: any) { onFlash(e.message || "Couldn't show the passcode", "warn"); }
    finally { setBusy(false); }
  }
  async function save(passcode: string | null) {
    setBusy(true);
    try {
      const r = await api.put<{ ok: boolean; has_passcode: boolean }>(`/assets/${assetId}/passcode`, { passcode });
      onChanged(!!r?.has_passcode); setEditing(false); setVal(""); setShown(null);
      onFlash(passcode ? "Passcode saved" : "Passcode removed");
    } catch (e: any) { onFlash(e.message || "Couldn't save the passcode", "warn"); }
    finally { setBusy(false); }
  }
  const link = "hit44 rounded font-medium text-primary hover:underline disabled:opacity-50";
  if (readOnly && !hasPasscode) return null;
  return (
    <div onClick={(e) => e.stopPropagation()} className={`${bare ? "mt-1" : "mt-3"} text-label text-ink-secondary`}>
      {editing ? (
        <div className="flex flex-wrap items-center gap-1.5">
          <button type="button" disabled={busy || !val.trim()} onClick={() => save(val.trim())} className={btnPrimary}>Save</button>
          <input type="password" autoComplete="off" autoFocus value={val} onChange={(e) => setVal(e.target.value)} aria-label="Device passcode"
            onKeyDown={(e) => { if (e.key === "Enter" && val.trim()) save(val.trim()); if (e.key === "Escape") { e.stopPropagation(); setEditing(false); } }}
            placeholder="New passcode" className="glass-input min-w-[120px] flex-1" />
          {hasPasscode && <button type="button" disabled={busy} onClick={() => save(null)} className="hit44 rounded font-medium text-rose-700 hover:underline">Remove</button>}
          <button type="button" onClick={() => { setEditing(false); setVal(""); }} className="hit44 rounded font-medium text-ink-secondary hover:text-ink-primary">Cancel</button>
        </div>
      ) : hasPasscode ? (
        <div className="flex items-center gap-2">
          <M n="lock" c="text-sm text-ink-tertiary" />
          <span>Passcode <span className="font-mono text-ink-secondary">{shown === null ? "••••" : unreadable ? "" : shown || "(empty)"}</span>{shown !== null && unreadable && "is saved but can't be read right now"}</span>
          {shown === null
            ? <button type="button" disabled={busy} onClick={reveal} className={link}>Show</button>
            : <button type="button" onClick={() => setShown(null)} className={link}>Hide</button>}
          {!readOnly && <button type="button" onClick={() => setEditing(true)} className="hit44 rounded font-medium text-ink-secondary hover:text-ink-primary">Change</button>}
        </div>
      ) : (
        <button type="button" onClick={() => setEditing(true)} className="hit44 flex items-center gap-1.5 rounded font-medium text-ink-secondary hover:text-primary"><M n="lock" c="text-sm text-ink-tertiary" />Add device passcode</button>
      )}
      {shown !== null && !editing && earlier.length > 0 && (
        <ul aria-label="Earlier passcodes" className="mt-1.5 space-y-0.5 pl-5">
          {earlier.map((e, i) => <li key={i}>Earlier{e.job ? `, ${e.job}` : ""}{e.label && e.label !== "Passcode" ? ` (${e.label})` : ""}: <span className="font-mono text-ink-secondary">{e.code}</span></li>)}
        </ul>
      )}
    </div>
  );
}

/* ---- several items per job ---- */
type JobItem = { id: string; asset_id?: string | null; asset?: { id: string; brand?: string; model?: string; serial?: string; imei?: string } | null;
  label?: string | null; complaint?: string | null; outcome: string; collected_at?: string | null; is_primary?: boolean; line_count: number; total: number;
  unbilled_lines?: number; unbilled_total?: number };
type JobLink = { id: string; order_number: string };
const itemName = (it: JobItem) => (it.asset ? [it.asset.brand, it.asset.model].filter(Boolean).join(" ") || it.asset.serial || "Item" : it.label || "Item");
const OUTCOMES: [string, string][] = [["open", "Open"], ["fixed", "Fixed"], ["cant_fix", "Can't fix"], ["declined", "Declined"]];
const OUT_TONE: Record<string, string> = { fixed: "bg-emerald-50 text-emerald-700 ring-emerald-200", cant_fix: "bg-amber-50 text-amber-700 ring-amber-200", declined: "bg-slate-100 text-ink-secondary ring-slate-200", open: "bg-white text-ink-primary ring-slate-300" };

// Settings › Industry & assets › "Several items per job". Hidden unless the shop has it on, except a
// job that already holds several items still lists them (read-only) after it's switched off.
function JobItems({ orderId, onFlash, onChanged, readOnly = false }: { orderId: string; onFlash: (m: string) => void; onChanged?: () => void; readOnly?: boolean }) {
  const { can } = useMe();
  const nav = useNavigate();
  const [st, setSt] = useState<{ enabled: boolean; items: JobItem[]; split_from?: JobLink | null; split_off?: JobLink[]; job_unbilled?: number } | null>(null);
  // "Collect & invoice": pick what the customer is taking now (null = not picking).
  const [pick, setPick] = useState<Set<string> | null>(null);
  const [jobLines, setJobLines] = useState<boolean | null>(null);
  const [busy, setBusy] = useState(false);
  const [adding, setAdding] = useState(false);
  const [cands, setCands] = useState<any[]>([]);
  const [pickAsset, setPickAsset] = useState(""); const [label, setLabel] = useState(""); const [complaint, setComplaint] = useState("");
  const load = () => api.get<any>(`/orders/${orderId}/items`).then((r) => setSt({ enabled: !!r.enabled, items: r.items || [], split_from: r.split_from, split_off: r.split_off || [], job_unbilled: r.job_unbilled || 0 })).catch(() => setSt(null));
  useEffect(() => { load(); setPick(null); /* eslint-disable-next-line */ }, [orderId]);
  if (!st || (!st.enabled && st.items.length < 2)) return null;
  const ro = !st.enabled || readOnly;
  async function call(fn: () => Promise<any>, ok?: string) {
    try { const r = await fn(); if (r?.items) setSt((s) => (s ? { ...s, items: r.items } : s)); if (ok) onFlash(ok); onChanged?.(); }
    catch (e: any) { onFlash(e?.message || "Couldn't save that"); }
  }
  function openAdd() { setAdding(true); setPickAsset(""); setLabel(""); setComplaint(""); api.get<any>(`/orders/${orderId}/items/candidates`).then((r) => setCands(r.items || [])).catch(() => setCands([])); }
  async function add() {
    if (!pickAsset && !label.trim()) return;
    await call(() => api.post(`/orders/${orderId}/items`, { asset_id: pickAsset || undefined, label: pickAsset ? undefined : label, complaint }), "Item added");
    setAdding(false);
  }
  const done = st.items.filter((i) => i.outcome !== "open").length;
  const waiting = st.items.filter((i) => !i.collected_at);
  const canBill = !ro && can("can_create_invoices") && waiting.length > 0;
  const canSplit = !ro && can("can_create_tickets");
  const picked = pick ? waiting.filter((i) => pick.has(i.id)) : [];
  const lastOut = picked.length > 0 && picked.length === waiting.length;
  const withJob = jobLines ?? lastOut;
  const pickTotal = picked.reduce((n, i) => n + (i.unbilled_total || 0), 0) + (withJob ? st.job_unbilled || 0 : 0);
  function startPick() { setPick(new Set()); setJobLines(null); setAdding(false); }
  function toggle(id: string) { setPick((p) => { const n = new Set(p || []); if (n.has(id)) n.delete(id); else n.add(id); return n; }); }
  async function collect() {
    if (!picked.length) return;
    setBusy(true);
    try {
      const r = await api.post<any>(`/orders/${orderId}/items/collect`, { item_ids: picked.map((i) => i.id), include_job_lines: withJob });
      onFlash(r.invoice ? `Invoice ${r.invoice.invoice_number} created for ${money(r.invoice.total)}. The job stays open.` : "Marked as collected. Nothing left to bill.");
      setPick(null); load(); onChanged?.();
    } catch (e: any) { onFlash(e?.message || "Couldn't collect those items"); }
    finally { setBusy(false); }
  }
  async function split(it: JobItem) {
    const msg = `Move ${itemName(it)}${it.line_count ? ` and its ${it.line_count} line${it.line_count === 1 ? "" : "s"} (${money(it.total)})` : ""} to a new job for the same customer? The two jobs stay linked.`;
    if (!(await confirmDialog(msg, { title: "Split into its own job", confirmLabel: "Split" }))) return;
    try {
      const r = await api.post<any>(`/orders/${orderId}/items/${it.id}/split`, {});
      onFlash(`${itemName(it)} is now job ${r.order_number}`);
      load(); onChanged?.();
    } catch (e: any) { onFlash(e?.message || "Couldn't split that item"); }
  }
  const links = [...(st.split_from ? [{ ...st.split_from, rel: "Split from" }] : []), ...(st.split_off || []).map((l) => ({ ...l, rel: "Split off" }))];
  return (
    <Section flush className="mt-6 !rounded-lg !border-0 shadow-control" title="Items on this job" icon="inventory" meta={st.items.length}
      description={`${done} of ${st.items.length} have a result${!st.enabled ? " · read-only, several items per job is off" : ""}`}
      actions={!ro && !adding && !pick ? (<>
        {canBill && <button onClick={startPick} className={btnSecondary}><M n="shopping_bag" c="text-sm" />Collect &amp; invoice</button>}
        <button onClick={openAdd} className={btnSecondary}><M n="add" c="text-sm" />Add item</button>
      </>) : undefined}>
      {links.length > 0 && (
        <div className="px-4 py-2 border-b border-slate-100 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-ink-tertiary">
          <M n="link" c="text-sm" />
          {links.map((l) => (
            <span key={l.id}>{l.rel} <button type="button" onClick={() => nav(`/orders?open=${l.id}`)} className="font-mono font-semibold text-primary hover:underline">{l.order_number}</button></span>
          ))}
        </div>
      )}
      {pick && (
        <div className="px-4 py-2.5 bg-primary/5 border-b border-primary/10 text-xs text-ink-primary">
          <span className="font-semibold">What is the customer taking now?</span> <span className="text-ink-secondary">Tick the items. They get one invoice for just their work, and the job stays open for the rest.</span>
        </div>
      )}
      {adding && (
        <div className="px-4 py-3 bg-slate-50/70 border-b border-slate-100 space-y-2">
          <div className="flex flex-wrap gap-2">
            {cands.length > 0 && (
              <TeklySelect value={pickAsset} onChange={(e) => { setPickAsset(e.target.value); if (e.target.value) setLabel(""); }} aria-label="Customer's item" className="glass-input h-9 rounded-xl px-2 text-xs font-medium min-w-[200px]">
                <option value="">Pick one of the customer's items…</option>
                {cands.map((a) => <option key={a.id} value={a.id}>{[a.brand, a.model].filter(Boolean).join(" ") || "Item"}{a.serial ? ` · ${a.serial}` : ""}</option>)}
              </TeklySelect>
            )}
            <input value={label} onChange={(e) => { setLabel(e.target.value); if (e.target.value) setPickAsset(""); }} placeholder={cands.length ? "Or type what it is" : "Makita grinder"} aria-label="Item name" className="glass-input h-9 flex-1 min-w-[180px] rounded-xl px-3 text-xs" />
          </div>
          <textarea value={complaint} onChange={(e) => setComplaint(e.target.value)} rows={2} placeholder="What's wrong with it?" aria-label="Problem" className="glass-input w-full rounded-lg px-3 py-2 text-xs" />
          <div className="flex gap-2">
            <button onClick={add} disabled={!pickAsset && !label.trim()} className={buttonClass("primary", "sm")}>Add item</button>
            <button onClick={() => setAdding(false)} className="px-3 py-1.5 rounded-lg text-xs font-semibold text-ink-secondary hover:bg-slate-100">Cancel</button>
          </div>
        </div>
      )}
      <div className="divide-y divide-slate-100">
        {st.items.map((it, n) => (
          <div key={it.id} className="px-4 py-3">
            <div className="flex items-start gap-3">
              {pick && !it.collected_at
                ? <input type="checkbox" checked={pick.has(it.id)} onChange={() => toggle(it.id)} aria-label={`Customer is taking ${itemName(it)}`} className="w-5 h-5 mt-1 accent-primary flex-shrink-0 cursor-pointer" />
                : <span className={`w-7 h-7 rounded-lg grid place-items-center text-xs font-semibold flex-shrink-0 ${pick ? "bg-slate-50 text-ink-tertiary" : "bg-slate-100 text-ink-secondary"}`}>{n + 1}</span>}
              <div className="flex-1 min-w-0">
                <div className="flex items-center gap-2 flex-wrap">
                  <span className="text-sm font-medium text-ink-primary">{itemName(it)}</span>
                  {it.asset?.serial && <span className="text-xs text-ink-tertiary">Serial <span className="font-mono">{it.asset.serial}</span></span>}
                  {it.is_primary && <span className="text-xs font-semibold px-1.5 py-0.5 rounded-md bg-primary/10 text-primary">Main item</span>}
                  {it.collected_at && <span className="text-xs font-semibold px-1.5 py-0.5 rounded-md bg-emerald-50 text-emerald-700">Collected</span>}
                </div>
                <ItemComplaint value={it.complaint || ""} readOnly={ro} onSave={(v) => call(() => api.patch(`/orders/${orderId}/items/${it.id}`, { complaint: v }))} />
                <div className="mt-2 flex flex-wrap items-center gap-1.5">
                  {readOnly ? (
                    <span className={`px-2.5 py-1 rounded-full text-xs font-semibold ring-1 ring-inset ${OUT_TONE[it.outcome] || OUT_TONE.open}`}>{OUTCOMES.find(([k]) => k === it.outcome)?.[1] || "Open"}</span>
                  ) : OUTCOMES.map(([k, l]) => (
                    <button key={k} type="button" disabled={ro} aria-pressed={it.outcome === k} onClick={() => call(() => api.patch(`/orders/${orderId}/items/${it.id}`, { outcome: k }))}
                      className={`hit44 px-2.5 py-1 rounded-full text-xs font-semibold ring-1 ring-inset transition-colors disabled:cursor-default ${it.outcome === k ? OUT_TONE[k] : "text-ink-tertiary ring-transparent hover:bg-slate-100"}`}>{l}</button>
                  ))}
                  {!pick && !readOnly && <label className={`ml-2 flex items-center gap-1.5 text-xs text-ink-secondary ${ro ? "" : "cursor-pointer"}`}>
                    <input type="checkbox" disabled={ro} checked={!!it.collected_at} onChange={(e) => call(() => api.patch(`/orders/${orderId}/items/${it.id}`, { collected: e.target.checked }))} className="accent-primary" />Collected
                  </label>}
                  <span className="ml-auto text-xs text-ink-tertiary tabular-nums">{it.line_count ? `${it.line_count} line${it.line_count === 1 ? "" : "s"} · ${money(it.total)}${it.collected_at && !it.unbilled_lines ? " · invoiced" : ""}` : "No lines yet"}</span>
                  {canSplit && !pick && !it.is_primary && !it.collected_at && st.items.length > 1 && (
                    <button type="button" aria-label={`Split ${itemName(it)} into its own job`} title="Split into its own job" onClick={() => split(it)}
                      className="w-7 h-7 rounded-lg grid place-items-center text-ink-tertiary hover:text-primary hover:bg-primary/5"><M n="call_split" c="text-sm" /></button>
                  )}
                  {!ro && !pick && !it.is_primary && (
                    <button type="button" aria-label={`Remove ${itemName(it)}`} title="Remove from this job"
                      onClick={async () => { if (await confirmDialog(`Remove ${itemName(it)} from this job? Its services and parts stay on the job, marked "whole job".`, { title: "Remove item", confirmLabel: "Remove", danger: true })) call(() => api.del(`/orders/${orderId}/items/${it.id}`), "Item removed"); }}
                      className="w-7 h-7 rounded-lg grid place-items-center text-ink-tertiary hover:text-rose-600 hover:bg-rose-50"><M n="delete" c="text-sm" /></button>
                  )}
                </div>
              </div>
            </div>
          </div>
        ))}
      </div>
      {pick && (
        <div className="px-4 py-3 border-t border-slate-100 bg-slate-50/70 flex flex-wrap items-center gap-3">
          <div className="flex items-center gap-2">
            <button onClick={collect} disabled={!picked.length || busy} className={btnPrimary}>
              {busy ? "Working…" : picked.length ? `Collect ${picked.length} & invoice ${money(pickTotal)}` : "Tick what they're taking"}
            </button>
            <button onClick={() => setPick(null)} className={btnGhost}>Cancel</button>
          </div>
          {(st.job_unbilled || 0) > 0 && (
            <label className="flex items-center gap-1.5 text-xs text-ink-secondary cursor-pointer">
              <input type="checkbox" checked={withJob} onChange={(e) => setJobLines(e.target.checked)} className="accent-primary" />
              Add whole-job charges ({money(st.job_unbilled)}){lastOut ? "" : " now"}
            </label>
          )}
        </div>
      )}
    </Section>
  );
}

// "Continue as a linked job": the job this one carries on from, and the jobs that carry it on.
function LinkedJobs({ orderId }: { orderId: string }) {
  const nav = useNavigate();
  const [l, setL] = useState<{ continued_from: JobLink | null; continued_in: JobLink[] } | null>(null);
  useEffect(() => { api.get<any>(`/orders/${orderId}/linked`).then(setL).catch(() => setL(null)); }, [orderId]);
  if (!l || (!l.continued_from && !(l.continued_in || []).length)) return null;
  const links = [...(l.continued_from ? [{ ...l.continued_from, rel: "Continued from" }] : []),
                 ...(l.continued_in || []).map((x) => ({ ...x, rel: "Continued in" }))];
  return (
    <div className="mt-5 flex flex-wrap items-center gap-x-3 gap-y-1 text-label text-ink-secondary">
      <M n="link" c="text-sm text-ink-tertiary" />
      {links.map((x) => (
        <span key={x.rel + x.id}>{x.rel} <button type="button" onClick={() => nav(`/orders?open=${x.id}`)} className="hit44 rounded font-medium tabular-nums text-primary hover:underline">{x.order_number}</button></span>
      ))}
    </div>
  );
}

function ItemComplaint({ value, readOnly, onSave }: { value: string; readOnly: boolean; onSave: (v: string) => void }) {
  const [v, setV] = useState(value);
  useEffect(() => { setV(value); }, [value]);
  if (readOnly) return value ? <p className="mt-1 text-xs text-ink-secondary">{value}</p> : null;
  return <input value={v} onChange={(e) => setV(e.target.value)} onBlur={() => { if (v !== value) onSave(v); }} placeholder="What's wrong with it?" aria-label="Problem"
    className="mt-1 w-full text-xs text-ink-secondary bg-transparent border-b border-transparent hover:border-slate-200 focus:border-primary/50 focus:outline-none py-0.5" />;
}

/* ---- field helpers ---- */
// The people one role list offers, plus whoever is on the job now.
const empOptions = (emps: Emp[], current: { id?: string; name?: string } | null | undefined, role: "in_managers" | "in_assignees") => {
  const list: Emp[] = emps.filter((e) => e[role] !== false || e.id === current?.id);
  if (current?.id && !list.some((e) => e.id === current.id)) list.unshift({ id: current.id, name: current.name || "Assigned" });
  return [<option key="" value="">Unassigned</option>, ...list.map((e) => <option key={e.id} value={e.id}>{e.name}</option>)];
};

/* ---- Notes editor ---- */
// Owner decision 2026-12-11: team notes take the place of "Manager notes" (orders.diagnosis, now
// copied into team notes by migration ch02); the bench notes and the conclusion are unchanged.
type BenchDraft = { tech?: string; concl?: string };
export function NotesEditor({ initTech, initConcl, teamNotes, draft, onSave, onPending, readOnly = false }: { initTech: string; initConcl: string; teamNotes: React.ReactNode; /** Kept by the job, so typed notes survive a tab change. */ draft?: Draft<BenchDraft>; onSave: (t: string, c: string) => Promise<boolean>; onPending?: (save: (() => Promise<boolean>) | null) => void; readOnly?: boolean }) {
  const [own] = useState(() => newDraft<BenchDraft>({}));
  const box = draft ?? own;
  const typed = useDraft(box);
  const tech = typed.tech ?? initTech, concl = typed.concl ?? initConcl;
  // Once the job holds the same words nothing is unsaved, and a later change made elsewhere shows here.
  useEffect(() => {
    if (typed.tech === initTech) box.set({ tech: undefined });
    if (typed.concl === initConcl) box.set({ concl: undefined });
  }, [box, typed, initTech, initConcl]);
  const dirty = tech !== initTech || concl !== initConcl;
  useEffect(() => { onPending?.(dirty ? () => onSave(tech, concl) : null); }, [dirty, tech, concl]);   // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => () => { if (!draft) onPending?.(null); }, []);   // eslint-disable-line react-hooks/exhaustive-deps
  const heading = "text-label font-medium text-ink-secondary";
  const read = (v: string) => <p className={`mt-1 whitespace-pre-wrap break-words text-sm leading-[22px] ${v ? "text-ink-primary" : "text-ink-tertiary"}`}>{v || "—"}</p>;
  return (
    <div className="grid items-start gap-x-6 gap-y-5 sm:grid-cols-2">
      <div className="min-w-0">{teamNotes}</div>
      {readOnly ? (
        <div className="min-w-0 space-y-4">
          <div><div className={heading}>Technician bench notes</div>{read(initTech)}</div>
          <div><div className={heading}>Conclusion the customer sees</div>{read(initConcl)}</div>
        </div>
      ) : (
        <div className="min-w-0">
          <div className={heading}>Technician bench notes</div>
          <textarea value={tech} onChange={(e) => box.set({ tech: e.target.value })} rows={2} aria-label="Technician working notes" className="glass-input mt-1.5 block w-full" placeholder="Working notes…" />
          <textarea value={concl} onChange={(e) => box.set({ concl: e.target.value })} rows={2} aria-label="Conclusion the customer sees" className="glass-input mt-2.5 block w-full" placeholder="Conclusion the customer sees…" />
          <button type="button" onClick={() => onSave(tech, concl)} className={`mt-3 ${btnSecondary}`}>Save notes</button>
        </div>
      )}
    </div>
  );
}

/* ---- Checklist rings ---- */
const SIMPLE_LIST = "Checklist";
// A thin progress arc: grey track, the filled share in blue, green once every check is done.
function ProgressRing({ pct, size = 40, label = true }: { pct: number; size?: number; label?: boolean }) {
  const sw = 3; const r = (size - sw) / 2; const len = 2 * Math.PI * r;
  const done = pct >= 100;
  return (
    <span className="relative grid place-items-center flex-shrink-0" style={{ width: size, height: size }} role="img" aria-label={`${pct}% done`}>
      <svg width={size} height={size} viewBox={`0 0 ${size} ${size}`} className="-rotate-90" aria-hidden>
        <circle cx={size / 2} cy={size / 2} r={r} fill="none" strokeWidth={sw} className="stroke-slate-200" />
        {pct > 0 && <circle cx={size / 2} cy={size / 2} r={r} fill="none" strokeWidth={sw} strokeLinecap="round"
          strokeDasharray={len} strokeDashoffset={len * (1 - Math.min(pct, 100) / 100)} className={done ? "stroke-emerald-500" : "stroke-primary"} />}
      </svg>
      {(label || done) && <span className={`absolute text-xs font-semibold tabular-nums ${done ? "text-emerald-700" : "text-ink-primary"}`}>{done ? <M n="check" c={size < 36 ? "text-sm" : "text-base"} /> : `${pct}%`}</span>}
    </span>
  );
}
type ListSummary = { done: number; total: number; name: string };
/** The job's checklists in numbers, for the tab's line and the Details row. null while it loads. */
function useChecklists(orderId: string, key: number): ListSummary[] | null {
  const [p, setP] = useState<ListSummary[] | null>(null);
  useEffect(() => { setP(null); }, [orderId]);
  useEffect(() => {
    let live = true;
    Promise.all([
      api.get<any>(`/orders/${orderId}/checklists`),
      api.get<any>(`/orders/${orderId}/checklist`).catch(() => null),   // the older simple list
    ]).then(([r, simple]) => {
      const cls = [...(r?.items || (Array.isArray(r) ? r : []))];
      if (simple?.items?.length) cls.push({ title: SIMPLE_LIST, items: simple.items });
      // The list endpoint sends a summary (items_done / items_total); older shapes carried done/total or the items.
      if (live) setP(cls.map((c: any) => ({ done: c.items_done ?? c.done ?? c.items?.filter((i: any) => i.done).length ?? 0, total: c.items_total ?? c.total ?? c.items?.length ?? 0, name: c.title || c.name || "Checklist" })));
    }).catch(() => { if (live) setP([]); });
    return () => { live = false; };
  }, [orderId, key]);
  return p;
}
function ChecklistLine({ lists, onOpen, canAdd }: { lists: ListSummary[] | null; onOpen: () => void; canAdd: boolean }) {
  const link = (text: string) => <button type="button" onClick={onOpen} className="hit44 rounded text-sm font-medium text-primary hover:underline">{text}</button>;
  if (!lists?.length) return <SheetLine title="Checklists" action={lists && canAdd && link("Add one")} note={lists ? "No checklists on this job." : "Loading checklists…"} />;
  return (
    <SheetLine title="Checklists" action={link("View")}
      note={<span className="flex flex-wrap gap-x-4 gap-y-1">{lists.map((c, i) => <span key={i}>{c.name}, <span className={`tabular-nums ${c.total > 0 && c.done >= c.total ? "text-emerald-700" : ""}`}>{c.done} of {c.total} done</span></span>)}</span>} />
  );
}

/* ---- Watch-out banner — prominent handling warnings for the asset + the customer ---- */
// Shown in the drawer's alert area only when there is a warning, or while editing one
// ("Add watch-out" lives in the header's ⋯ menu).
function WatchOutBanner({ device, client, editing, setEditing, onChanged, onFlash, onPending, readOnly = false }: {
  device?: { id?: string; watch_out?: string | null } | null;
  client?: { id?: string; name?: string; watch_out?: string | null } | null;
  editing: boolean; setEditing: (v: boolean) => void;
  onChanged: () => void; onFlash: (m: string) => void;
  onPending?: (save: (() => Promise<boolean>) | null) => void;
  readOnly?: boolean;
}) {
  const [dev, setDev] = useState(device?.watch_out || "");
  const [cli, setCli] = useState(client?.watch_out || "");
  const [busy, setBusy] = useState(false);
  useEffect(() => { setDev(device?.watch_out || ""); setCli(client?.watch_out || ""); }, [device?.watch_out, client?.watch_out, device?.id, client?.id]);
  const hasAny = !!(device?.watch_out || client?.watch_out);
  async function save() {
    setBusy(true);
    try {
      if (client?.id && (cli || "") !== (client.watch_out || "")) await api.patch(`/clients/${client.id}`, { watch_out: cli || null });
      if (device?.id && (dev || "") !== (device.watch_out || "")) await api.put(`/assets/${device.id}`, { watch_out: dev || null });
      onFlash("Warnings saved"); setEditing(false); onChanged(); return true;
    } catch (e: any) { onFlash(e.message || "Could not save"); return false; } finally { setBusy(false); }
  }
  const dirty = editing && ((cli || "") !== (client?.watch_out || "") || (dev || "") !== (device?.watch_out || ""));
  useEffect(() => { onPending?.(dirty ? save : null); }, [dirty, cli, dev]);   // eslint-disable-line react-hooks/exhaustive-deps
  if (!hasAny && !editing) return null;
  return (
    <div className="rounded-md border border-amber-200 bg-amber-50 px-3.5 py-2.5">
      {editing ? (
        <div className="space-y-2">
          <div className="flex items-center gap-1.5 text-xs font-semibold text-amber-900"><M n="warning" c="text-sm" />Watch-outs</div>
          {device?.id && <input value={dev} onChange={(e) => setDev(e.target.value)} aria-label="Asset warning" placeholder="Battery swollen, handle with care" className={`${houseInput} w-full`} />}
          {client?.id && <input value={cli} onChange={(e) => setCli(e.target.value)} aria-label="Customer warning" placeholder={`Customer warning${client.name ? ` for ${client.name}` : ""}`} className={`${houseInput} w-full`} />}
          <div className="flex gap-2"><button onClick={save} disabled={busy} className={btnPrimary}>Save</button><button onClick={() => { setEditing(false); setDev(device?.watch_out || ""); setCli(client?.watch_out || ""); }} className={btnGhost}>Cancel</button></div>
        </div>
      ) : (
        <div className="flex items-start gap-2">
          <M n="warning" c="text-base text-amber-600 mt-0.5" />
          <div className="flex-1 space-y-0.5 text-label">
            {device?.watch_out && <div className="text-amber-900"><span className="font-semibold">Asset:</span> {device.watch_out}</div>}
            {client?.watch_out && <div className="text-amber-900"><span className="font-semibold">Customer:</span> {client.watch_out}</div>}
          </div>
          {!readOnly && <button onClick={() => setEditing(true)} className="text-xs font-semibold text-amber-800 hover:text-amber-950">Edit</button>}
        </div>
      )}
    </div>
  );
}

/* ---- Intake condition photos — how the device looked at check-in (dispute protection) ---- */
type IntakePhoto = { id: string; url: string; marked_id?: string; marked_url?: string };
function IntakePhotos({ orderId, photos, onChanged, onFlash, readOnly = false }: {
  orderId: string; photos?: IntakePhoto[]; onChanged: () => void; onFlash: (m: string) => void; readOnly?: boolean;
}) {
  const [busy, setBusy] = useState(false);
  const [annotate, setAnnotate] = useState<IntakePhoto | null>(null);
  const [showOrig, setShowOrig] = useState<Record<string, boolean>>({});   // 144dg — per-photo original⇄marked toggle
  const list = photos || [];
  async function save(ids: string[]) {
    await api.patch(`/orders/${orderId}/intake-photos`, { photos: ids }); onChanged();
  }
  async function saveMarkup(origId: string, dataUrl: string) {
    try {
      const r = await api.post<any>("/media", { data: dataUrl, name: "markup.jpg", mime: "image/jpeg" });
      // 144dg — keep the untouched original; attach the marked copy as a linked derivative
      await api.patch(`/orders/${orderId}/intake-markups`, { original_id: origId, marked_id: r.id });
      setAnnotate(null); onChanged(); onFlash("Markup saved");
    } catch (e: any) { onFlash(e.message || "Could not save markup"); }
  }
  async function add(files: FileList | null) {
    if (!files?.length) return;
    setBusy(true);
    try {
      const ids = list.map((p) => p.id);
      for (const f of Array.from(files)) {
        const data = await fileForUpload(f);
        const r = await api.post<any>("/media", { data, name: f.name, mime: dataUrlMime(data, f.type) });
        ids.push(r.id);
      }
      await save(ids); onFlash("Photos added");
    } catch (e: any) { onFlash(e.message || "Upload failed (file may be too large)"); }
    finally { setBusy(false); }
  }
  async function remove(id: string) {
    setBusy(true);
    try { await save(list.filter((p) => p.id !== id).map((p) => p.id)); }
    catch (e: any) { onFlash(e.message || "Could not remove"); } finally { setBusy(false); }
  }
  return (
    <SheetLine title="Intake photos"
      action={!readOnly &&
        <label className={`${btnSecondary} cursor-pointer focus-within:ring-2 focus-within:ring-primary ${busy ? "pointer-events-none opacity-50" : ""}`}>
          <input type="file" accept="image/*" multiple className="sr-only" onChange={(e) => { add(e.target.files); e.currentTarget.value = ""; }} />
          <M n="add" c="text-base text-ink-tertiary" />{busy ? "Uploading…" : "Add photos"}
        </label>}
      note={list.length ? "How the device looked at check-in." : readOnly ? "No photos." : "No photos yet. Snap how the device arrived to protect against disputes."}>
      {list.length > 0 && (
        <div className="flex flex-wrap gap-3 pb-1 pr-2 pt-4">
          {list.map((p) => {
            const hasMark = !!p.marked_url;
            const viewUrl = hasMark && !showOrig[p.id] ? p.marked_url! : p.url;
            return (
            <span key={p.id} className="relative group">
              <AuthedImage src={viewUrl} alt="intake" onClick={() => (readOnly ? openAuthedDoc(viewUrl) : setAnnotate(p))} className="w-16 h-16 rounded-lg object-cover border border-slate-200 bg-slate-100 cursor-pointer" />
              {hasMark && <span className="absolute top-0.5 left-0.5 text-xs leading-4 font-semibold bg-white/95 text-ink-primary px-1 rounded shadow-sm">{showOrig[p.id] ? "Original" : "Marked"}</span>}
              {/* mark up always edits the ORIGINAL, so re-marking stays non-destructive */}
              {!readOnly && <button onClick={() => setAnnotate(p)} className="absolute bottom-0.5 left-0.5 w-5 h-5 rounded-md bg-slate-800/85 text-white flex items-center justify-center opacity-0 group-hover:opacity-100 focus-visible:opacity-100" title="Mark up"><M n="edit" c="text-[12px]" /></button>}
              {hasMark && <button onClick={() => setShowOrig((s) => ({ ...s, [p.id]: !s[p.id] }))} className="absolute bottom-0.5 right-0.5 w-5 h-5 rounded-md bg-slate-800/85 text-white flex items-center justify-center opacity-0 group-hover:opacity-100 focus-visible:opacity-100" title={showOrig[p.id] ? "Show marked" : "Show original"}><M n="swap_horiz" c="text-[12px]" /></button>}
              {!readOnly && <button onClick={() => remove(p.id)} aria-label="Remove photo" title="Remove" className="absolute -top-2 -right-2 w-6 h-6 rounded-full bg-white text-ink-secondary border border-slate-200 shadow-sm grid place-items-center hover:text-rose-600 hover:border-rose-200"><M n="close" c="text-sm" /></button>}
            </span>
            );
          })}
        </div>
      )}
      {annotate && <PhotoAnnotator src={annotate.url} onSave={(d) => saveMarkup(annotate.id, d)} onClose={() => setAnnotate(null)} />}
    </SheetLine>
  );
}

/* ---- Custom line (3): not in the catalog — optionally saved to it as a product or service ---- */
function CustomLineForm({ orderId, forItem, kitId, onFlash, onClose, onAdded }: { orderId: string; forItem: string; kitId?: string; onFlash: (m: string) => void; onClose: () => void; onAdded: () => void }) {
  const { can } = useMe();
  const canProduct = can("can_add_custom_product"), canService = can("can_add_custom_service");
  const [type, setType] = useState<"product" | "service">(canProduct ? "product" : "service");
  const [name, setName] = useState(""); const [qty, setQty] = useState(1);
  const [price, setPrice] = useState(""); const [cost, setCost] = useState("");
  const [save, setSave] = useState(false); const [sku, setSku] = useState(""); const [barcode, setBarcode] = useState("");
  const [busy, setBusy] = useState(false);
  const lineKey = useRef(idempotencyKey());   // council M13: a retried add lands once
  const canSave = type === "product" ? can("can_create_products") : can("can_edit_labors");
  const canCost = can("can_set_cost_price");
  async function submit() {
    if (!name.trim()) { onFlash("Give the item a name"); return; }
    setBusy(true);
    try {
      const r = await api.postOnce<any>(`/orders/${orderId}/lines`, {
        description: name.trim(), kind: "custom", line_type: type === "product" ? "part" : "labour",
        qty, unit_price: Number(price) || 0, ...(canCost ? { cost_price: Number(cost) || 0 } : {}),
        ...(forItem ? { order_item_id: forItem } : {}),
        // only catalog items can go inside a kit, so a one-off line stays an extra
        ...(kitId && save && canSave ? { bundle_group_id: kitId } : {}),
        ...(save && canSave ? { save_to_catalog: true, catalog_kind: type,
          ...(type === "product" ? { catalog_sku: sku.trim() || null, catalog_barcode: barcode.trim() || null } : {}) } : {}),
      }, lineKey.current);
      rememberOrderVersion(orderId, r?.updated_at);   // N6
      lineKey.current = idempotencyKey();
      onFlash(save && canSave ? `Added and saved to the catalog${r?.margin_warning ? `. ${r.margin_warning}` : ""}` : (r?.margin_warning ? `Added. ${r.margin_warning}` : "Line added"));
      onAdded();
    } catch (e: any) { onFlash(e.message || "Could not add line"); setBusy(false); }
  }
  const lbl = "block text-xs font-semibold text-ink-tertiary mb-1";
  const inp = "glass-input h-9 w-full px-2 rounded-xl text-xs";
  return (
    <div className="space-y-2.5">
      <div className="flex items-center justify-between">
        <div role="radiogroup" aria-label="Item type" className="inline-flex p-0.5 rounded-lg bg-slate-100 border border-slate-200">
          {canProduct && <button type="button" role="radio" aria-checked={type === "product"} onClick={() => setType("product")} className={`hit44 px-2.5 py-1 rounded-md text-xs font-semibold ${type === "product" ? "bg-white text-ink-primary shadow-sm" : "text-ink-secondary"}`}>Product</button>}
          {canService && <button type="button" role="radio" aria-checked={type === "service"} onClick={() => setType("service")} className={`hit44 px-2.5 py-1 rounded-md text-xs font-semibold ${type === "service" ? "bg-white text-ink-primary shadow-sm" : "text-ink-secondary"}`}>Service</button>}
        </div>
        <button type="button" aria-label="Close custom item" onClick={onClose} className="text-ink-tertiary hover:text-ink-primary"><M n="close" c="text-sm" /></button>
      </div>
      <div className="flex flex-wrap items-end gap-2">
        <div className="flex-1 min-w-[180px]"><label className={lbl}>Name</label><input autoFocus aria-label="Name" value={name} onChange={(e) => setName(e.target.value)} placeholder={type === "product" ? "Ribbon cable 30 cm" : "Water damage clean"} className={inp} /></div>
        <div className="w-16"><label className={lbl}>Qty</label><input type="number" min={1} aria-label="Qty" value={qty} onChange={(e) => setQty(Math.max(1, Number(e.target.value) || 1))} className={inp} /></div>
        <div className="w-24"><label className={lbl}>Price</label><input type="number" min={0} aria-label="Price" value={price} onChange={(e) => setPrice(e.target.value)} className={`${inp} text-right`} /></div>
        {canCost && <div className="w-24"><label className={lbl}>Cost</label><input type="number" min={0} aria-label="Cost" value={cost} onChange={(e) => setCost(e.target.value)} className={`${inp} text-right`} /></div>}
      </div>
      {canSave && (
        <label className="flex items-center gap-2 text-xs text-ink-secondary cursor-pointer">
          <input type="checkbox" checked={save} onChange={(e) => setSave(e.target.checked)} />
          Save to catalog so it can be picked next time
        </label>
      )}
      {save && canSave && type === "product" && (
        <div className="flex flex-wrap gap-2">
          <div className="w-40"><label className={lbl}>SKU (optional)</label><input aria-label="SKU" value={sku} onChange={(e) => setSku(e.target.value)} className={`${inp} font-mono`} /></div>
          <div className="w-44"><label className={lbl}>Barcode (optional)</label><input aria-label="Barcode" value={barcode} onChange={(e) => setBarcode(e.target.value)} className={`${inp} font-mono`} /></div>
        </div>
      )}
      <div className="flex justify-end gap-2">
        <button type="button" onClick={onClose} className={buttonClass("secondary", "md")}>Cancel</button>
        <button type="button" onClick={submit} disabled={busy || !name.trim()} className={buttonClass("primary", "md")}>{busy ? "Adding…" : save && canSave ? "Add and save" : "Add"}</button>
      </div>
    </div>
  );
}

/* ---- Services tab ---- */
// A line's kind in plain words: parts are products, labour is a service, a bundle is a kit.
const LINE_KIND: Record<string, string> = { part: "Product", product: "Product", labour: "Service", labor: "Service", service: "Service", custom: "Custom", bundle: "Kit", membership: "Plan" };
// A line inside its kit is stored as "Screen replacement labour (Screen Replacement Kit)". Under the
// kit's header the suffix only repeats the header, so the row shows it without. Display only —
// the description itself (API, prints, aria-labels, the "By technician" view) keeps the full name.
export function displayName(description: string, kitName?: string | null): string {
  if (!kitName) return description;
  const suffix = ` (${kitName})`;
  return description.endsWith(suffix) && description.length > suffix.length ? description.slice(0, -suffix.length) : description;
}
const lineKindLabel = (l: Line) => LINE_KIND[(l.kind || l.line_type || "").toLowerCase()] || humanize(l.kind || l.line_type) || "Item";
export function ServicesTab({ orderId, locationId, deviceId, lines, total, tax, onFlash, onChanged, labor, onClockIn, isEstimate, emps, locked, lockNote, recsLocked }: { orderId: string; locationId?: string; deviceId?: string; lines?: Line[]; total?: number; tax?: number; onFlash: (m: string) => void; onChanged?: () => void; labor?: any; onClockIn?: (lineId: string) => void; isEstimate?: boolean; emps?: { id: string; name: string }[]; locked?: boolean; lockNote?: string; recsLocked?: boolean }) {
  const { can } = useMe();
  const seePrices = can("can_view_item_prices");   // off: the API leaves line prices out
  const [recsVersion, setRecsVersion] = useState(0);   // bumped when a deferred item becomes a draft
  const _runningLine = (lineId: string) => (labor?.entries || []).some((e: any) => e.running && e.order_line_id === lineId);
  // 144av: per-line actual clocked hours (from /labor by_line), employee-name lookup, and the
  // grouping toggle — flat (Orderry default) vs technician swimlanes (council: a lens, not home).
  const empName = (id?: string | null) => (emps || []).find((e) => e.id === id)?.name || "Unassigned";
  const empAvatarName = (id?: string | null) => (id ? (emps || []).find((e) => e.id === id)?.name : undefined);
  const _lineActualH = (lineId: string) => { const bl = (labor?.by_line || []).find((b: any) => b.order_line_id === lineId); return (bl?.total_seconds || 0) / 3600; };
  const [groupBy, setGroupBy] = useState(false);               // false = flat list (default)
  const [assignOpen, setAssignOpen] = useState<string | null>(null);  // line id whose picker is open
  const [qtyOpen, setQtyOpen] = useState<string | null>(null);   // the line whose quantity/discount editor is open
  const [splitRatio, setSplitRatio] = useState(0.5);                   // 144ax G8 — primary's share
  const [splitOpen, setSplitOpen] = useState(false);                   // split choices folded until asked for
  const [techQuery, setTechQuery] = useState("");                      // filter, shown for bigger teams
  async function patchLine(lineId: string, body: any) {
    try { const r = await api.patch<any>(`/orders/${orderId}/lines/${lineId}`, body); rememberOrderVersion(orderId, r?.updated_at); onChanged?.(); }
    catch (e: any) { onFlash(e.message || "Could not update line"); }
  }
  // Removing a line or a whole kit goes through the server, which returns stock for parts, re-spreads
  // a fixed kit price over what's left, and refuses lines already on an invoice. Same right as adding.
  const canRemove = (l: Line) => !locked && (l as any).kind !== "membership"
    && (kindOf(l).includes("serv") || kindOf(l).includes("lab") ? can("can_add_services") : can("can_add_products"));
  async function removeLine(l: Line) {
    if (!(await confirmDialog(`Remove "${l.description || "this line"}" from the job?${kindOf(l).includes("prod") || kindOf(l).includes("part") ? " Parts taken from stock go back." : ""}`,
      { title: "Remove line?", confirmLabel: "Remove", danger: true }))) return;
    try { await api.del(`/orders/${orderId}/lines/${l.id}`); onFlash("Line removed"); onChanged?.(); }
    catch (e: any) { onFlash(e.message || "Could not remove the line"); }
  }
  async function removeKit(name: string, kitLines: Line[]) {
    if (!(await confirmDialog(`Remove ${name} and its ${kitLines.length} ${kitLines.length === 1 ? "item" : "items"} from the job? Parts taken from stock go back.`,
      { title: "Remove kit?", confirmLabel: "Remove kit", danger: true }))) return;
    // One call: the whole kit goes or none of it does (never half a kit with its price re-spread).
    const gid = (kitLines[0] as any)?.bundle_group_id;
    try { await api.del(`/orders/${orderId}/kits/${gid}`); onFlash(`${name} removed`); }
    catch (e: any) { onFlash(e.message || `Couldn't remove ${name}. Try again.`); }
    finally { onChanged?.(); }
  }
  // Several items per job: which item a line is for ("" = whole job). Shown only when the shop has it on.
  const [jobItems, setJobItems] = useState<JobItem[]>([]);
  const [itemsOn, setItemsOn] = useState(false);
  const [forItem, setForItem] = useState("");
  useEffect(() => { api.get<any>(`/orders/${orderId}/items`).then((r) => { setItemsOn(!!r.enabled); setJobItems(r.items || []); }).catch(loadFailed("job items")); }, [orderId, lines]);
  const tagging = itemsOn && jobItems.length > 1;
  const [filter, setFilter] = useState("All");
  const [adding, setAdding] = useState(false);
  // Council M13: one key per item until its add has gone through, so a double click or a retry
  // after a timeout can't add it twice (and take stock twice).
  const addKeys = useRef<Record<string, string>>({});
  const [custom, setCustom] = useState(false);     // 3: a line that isn't in the catalog (yet)
  const [intoKit, setIntoKit] = useState<{ id: string; name: string } | null>(null);   // add the pick inside this kit
  const binsOn = useBinsEnabled();
  // A product waiting for its bins, or for the serial of the unit going in.
  const [taking, setTaking] = useState<{ pick: CatalogItem; held: HeldBin[]; picks: BinPick[]; serialized: boolean; mustName: boolean; serials: string[] } | null>(null);
  // Picking from search adds the line straight away with quantity 1; quantity and discount are
  // changed on the line itself (LineQtyEditor). Stock shows in the search results before picking.
  // A product in one bin comes from it; one in several places first asks where to take it from.
  async function pickItem(pick: CatalogItem) {
    if (adding) return;
    setTaking(null);
    let picks: BinPick[] = [];
    if (binsOn && locationId && pick.kind === "product" && pick.ref_id && !isEstimate) {
      let s: { serialized?: boolean; items: BinStockRow[] } | null = null;
      try { s = await api.get(`/inventory/parts/${pick.ref_id}/stock`); } catch { /* silent: no stock detail, so the server picks the bin */ }
      const held = heldAt(s?.items || [], locationId);
      picks = fitPicks(undefined, held, 1);
      if (pickedQty(picks) < 1) picks = [];      // less than one here: the line is still for 1, and the server says what's short
      let named = 0;      // units here with a recorded serial: stock counted in before serials were on has none
      if (s?.serialized && held.length) {
        try {
          const r = await api.get<{ items: { status: string; location_id?: string | null }[] }>(`/serials?part_id=${encodeURIComponent(pick.ref_id)}&status=in_stock&limit=500`);
          named = (r.items || []).filter((u) => u.status === "in_stock" && (!u.location_id || u.location_id === locationId)).length;
        } catch (e) { loadFailed("serials")(e); }
      }
      if (named || (picks.length && held.length > 1)) {
        setTaking({ pick, held, picks, serialized: named > 0, mustName: named >= held.reduce((n, h) => n + h.available, 0), serials: [] }); return;
      }
    }
    await addLine(pick, picks);
  }
  const takeProblem = !taking ? null : taking.serialized ? (taking.serials.length || !taking.mustName ? null : "Scan or choose the unit first.")
    : taking.picks.length ? pickProblem(taking.held, taking.picks, pickedQty(taking.picks)) : "Enter how many to take.";
  async function addLine(pick: CatalogItem, picks: BinPick[] = [], serial?: string) {
    if (adding) return;
    setAdding(true);
    try {
      const key = (addKeys.current[pick.ref_id] ||= idempotencyKey());
      const r = await api.postOnce<any>(`/orders/${orderId}/lines`, {
        description: pick.name, kind: pick.kind,
        line_type: pick.kind === "service" ? "labour" : "part",
        ref_id: pick.ref_id, qty: pickedQty(picks) || 1, unit_price: pick.price || 0,
        ...(tagging && forItem ? { order_item_id: forItem } : {}),
        ...(intoKit && pick.kind !== "bundle" ? { bundle_group_id: intoKit.id } : {}),
        ...(serial ? { serial_number: serial } : picks.length ? { bins: picks } : {}),
      }, key);
      rememberOrderVersion(orderId, r?.updated_at);   // N6
      delete addKeys.current[pick.ref_id];
      const short = pick.kind === "product" && pick.available != null && pick.available < (pickedQty(picks) || 1);
      const out = !short ? "" : pick.available! <= 0 ? ". It's out of stock: order or transfer it" : `. Only ${pick.available} in stock: order or transfer the rest`;
      const inKitNow = intoKit && pick.kind !== "bundle";
      onFlash(r?.margin_warning ? `${pick.name} added. ${r.margin_warning}` : `${inKitNow ? `Added to ${intoKit!.name}` : `${pick.name} added`}${out}`);
      setIntoKit(null); setTaking(null);
      onChanged?.();
    } catch (e: any) {
      onFlash(e.message || "Could not add line");
      // Someone took from a chosen bin meanwhile: show what the bins hold now, so another can be picked here.
      if (binsChanged(e) && picks.length) try {
        const held = heldAt((await api.get<{ items: BinStockRow[] }>(`/inventory/parts/${pick.ref_id}/stock`)).items || [], locationId);
        setTaking((t) => t && { ...t, held, picks: chosen(t.picks) ? t.picks : fitPicks(undefined, held, pickedQty(t.picks)) });
      } catch { /* silent: the refusal is already on screen */ }
    }
    finally { setAdding(false); }
  }

  const kindOf = (l: Line) => (l.kind || l.line_type || "item").toLowerCase();
  // Which filter tab a line belongs to. Lines carry kind (service/product/custom) and line_type
  // (labour/part): a custom labour line is a service. Kit items are ordinary lines tagged with a kit.
  const lineGroup = (l: Line): "Services" | "Products" => {
    const k = kindOf(l); const t = String((l as any).line_type || "").toLowerCase();
    return k.includes("prod") || k.includes("part") || (!k.includes("serv") && t === "part") ? "Products" : "Services";
  };
  const inKit = (l: Line) => !!(l as any).bundle_group_id || kindOf(l).includes("bundle");
  const matches = (l: Line, f: string) => f === "All" || (f === "Kits" ? inKit(l) : lineGroup(l) === f);
  const countFor = (f: string) => f === "Kits"   // kits, not the items inside them
    ? new Set((lines || []).filter(inKit).map((l) => (l as any).bundle_group_id || l.id)).size
    : (lines || []).filter((l) => matches(l, f)).length;
  const shown = (lines || []).filter((l) => matches(l, filter));
  // 144av #4 — flat by default; "By technician" groups into swimlanes (council: a lens, opt-in).
  const groups: Record<string, Line[]> = {};
  if (groupBy) shown.forEach((l) => { const k = l.technician_id || "Unassigned"; (groups[k] ||= []).push(l); });
  else groups[""] = shown;
  const dot = ["bg-slate-400", "bg-slate-400", "bg-slate-400", "bg-slate-400"];   // neutral: names tell technicians apart, not colours
  const [bookedEdit, setBookedEdit] = useState<string | null>(null);   // line whose booked-hours box is open
  // One column grid for every row (and the kit header) so all amounts line up:
  // name + meta | actions | amount | remove slot (always reserved). Rows under a kit header are
  // indented by KitGroupHeader so their names line up with the kit name.
  const rowGrid = "grid grid-cols-[minmax(0,1fr)_auto_88px_40px] items-center gap-x-3";
  const hrs = (h: number) => `${+h.toFixed(2)} h`;

  // 144av #1+#2+#3 — one line row; service/labour lines add assignee and booked-vs-actual.
  // `kit` is set when the row sits under its kit header: the name drops the "(Kit name)" suffix
  // there, and in a fixed-price kit the row amounts go quiet so the kit total reads as the price.
  const renderLine = (l: Line, kit?: { name: string; fixed: boolean }) => {
    const k = kindOf(l);
    const isServ = k.includes("serv") || k.includes("lab");
    const co = l.co_technicians || [];
    const actualH = _lineActualH(l.id);
    const booked = Number(l.booked_hours || 0);
    const eff = booked > 0 && actualH > 0 ? Math.round((booked / actualH) * 100) : null;
    const openPick = assignOpen === l.id;
    const full = l.description || "Item";
    const qtyN = Number(l.qty ?? 1);
    const onPlan = !!(l as any).membership_id;
    const discTxt = l.discount && !onPlan ? (l.discount_type === "pct" ? `−${l.discount}%` : `−${money(Number(l.discount))}`) : "";
    const amountTxt = [seePrices ? `${qtyN} × ${money(l.unit_price)}` : `Qty ${qtyN}`, seePrices ? discTxt : ""].filter(Boolean).join(" · ");
    const editable = !locked && (l as any).kind !== "membership" && !onPlan;
    const taggable = !locked && (l as any).kind !== "membership" && !(l as any).bundle_group_id;   // a kit's lines stay with the kit
    const tagged = jobItems.find((it) => it.id === l.order_item_id);
    const techName = <>
      {co.length > 1 ? (
        <span className="flex -space-x-1.5">{co.map((c) => <span key={c.employee_id} className="rounded-full ring-1 ring-white"><Avatar name={empAvatarName(c.employee_id)} personId={c.employee_id} size={18} /></span>)}</span>
      ) : (
        <Avatar name={empAvatarName(l.technician_id)} personId={l.technician_id} size={18} />
      )}
      <span className="font-medium text-ink-secondary">{co.length > 1 ? `${co.length} techs · split` : empName(l.technician_id)}</span>
    </>;
    return (
      <div key={l.id} className={`group/row ${rowGrid} px-4 py-3 min-h-[56px] gap-y-1.5 hover:bg-slate-50/50 transition-colors`}>
        <div className="min-w-0">
          <h5 className="text-sm font-medium text-ink-primary truncate" title={full}>{displayName(full, kit?.name)}</h5>
          <p className="text-xs text-ink-secondary tabular-nums">{lineKindLabel(l)}{" · "}
            {editable ? <span {...clickable(() => setQtyOpen(l.id))} className="cursor-pointer hover:text-ink-primary">{amountTxt}</span> : amountTxt}
            {binsOn && !!l.bins?.length && ` · From ${l.bins.join(", ")}`}
            {onPlan && (l as any).kind !== "membership" && <Badge tone="info" size="sm" className="ml-1.5 gap-1"><M n="workspace_premium" c="text-xs" />{Number(l.discount) >= 100 ? "Covered by plan" : `Plan ${l.discount}% off`}</Badge>}</p>
          {tagging && !taggable && <p className="text-xs text-ink-secondary">For: {tagged ? itemName(tagged) : "whole job"}</p>}
          {tagging && taggable && (
            <TeklySelect value={l.order_item_id || ""} onChange={(e) => patchLine(l.id, { order_item_id: e.target.value })} aria-label={`Which item ${l.description || "this line"} is for`}
              className={`mt-1.5 max-w-[240px] ${houseInput}`}>
              <option value="">For: whole job</option>{jobItems.map((it) => <option key={it.id} value={it.id}>For: {itemName(it)}</option>)}
            </TeklySelect>
          )}
        </div>
        <div className="flex items-center">
          {!isEstimate && onClockIn && isServ && (
            _runningLine(l.id)
              ? <span className="flex items-center gap-1.5 text-xs font-medium text-emerald-700"><span className="w-1.5 h-1.5 rounded-full bg-emerald-500 animate-pulse" />Running</span>
              : <button type="button" onClick={() => onClockIn(l.id)} title={`Clock into ${l.description || "this line"}`}
                  className="hit44 h-8 px-2.5 rounded-lg border border-slate-200 text-xs font-medium text-ink-secondary hover:bg-slate-50 flex items-center gap-1 whitespace-nowrap"><M n="play_arrow" c="text-sm" />Clock in</button>
          )}
        </div>
        <div className="text-right">
          {/* The price is the big, obvious target for "change quantity or discount" (the grey 1 × €12 works too). */}
          {editable ? (
            <button type="button" data-qty-anchor={l.id} onClick={() => setQtyOpen(qtyOpen === l.id ? null : l.id)} aria-haspopup="dialog" aria-expanded={qtyOpen === l.id}
              aria-label={`Change quantity${can("can_set_discount") && !kit?.fixed ? " or discount" : ""} for ${full}`} title="Change quantity or discount"
              className={`hit44 group -my-1 -mr-2 inline-flex min-h-10 min-w-[72px] items-center justify-end gap-1.5 rounded-lg border px-2 py-1 transition-colors group-hover/row:border-slate-200 group-hover/row:bg-white hover:shadow-sm ${qtyOpen === l.id ? "border-primary/40 bg-white shadow-sm" : "border-transparent"}`}>
              <M n="edit" c="text-sm text-ink-tertiary opacity-0 transition-opacity group-hover/row:opacity-100" />
              <span>
                {seePrices && onPlan && Number(l.discount) > 0 && <span className="block tabular-nums text-xs text-ink-tertiary line-through">{money(qtyN * (l.unit_price ?? 0))}</span>}
                <span className={`block tabular-nums text-sm font-medium ${kit?.fixed ? "text-ink-tertiary" : "text-ink-primary"}`}>{seePrices ? money(l.total) : `Qty ${qtyN}`}</span>
              </span>
            </button>
          ) : seePrices && <>
            {/* A plan-covered line shows what the member would have paid, struck through. */}
            {onPlan && Number(l.discount) > 0 && <p className="tabular-nums text-xs text-ink-tertiary line-through">{money(qtyN * (l.unit_price ?? 0))}</p>}
            <p className={`tabular-nums text-sm font-medium ${kit?.fixed ? "text-ink-tertiary" : "text-ink-primary"}`}>{money(l.total)}</p>
          </>}
          {qtyOpen === l.id && (
            <LineQtyEditor lineId={l.id} label={full} qty={qtyN} discount={Number(l.discount || 0)}
              canDiscount={can("can_set_discount") && !kit?.fixed && (l.discount_type || "pct") === "pct"}
              onSave={(body) => patchLine(l.id, body)} onClose={() => setQtyOpen(null)} />
          )}
        </div>
        <div className="w-10 h-10">
          {canRemove(l) && (
            <button type="button" onClick={() => removeLine(l)} aria-label={`Remove ${l.description || "line"}`} title="Remove from job"
              className="w-10 h-10 grid place-items-center rounded-lg text-ink-tertiary hover:text-rose-600 hover:bg-rose-50"><M n="delete" c="text-base" /></button>
          )}
        </div>
        {/* 144av — assignee + booked/actual on service & labour lines only */}
        {isServ && (
          <div className="col-start-1 col-span-4 -mt-0.5 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-ink-secondary">
            {/* #1 assignee chip + #3 any co-techs */}
            <div>
              {locked ? <span className="flex items-center gap-1.5 h-8">{techName}</span> : (
              <button type="button" data-assign-for={l.id} aria-haspopup="menu" aria-expanded={openPick} onClick={() => { setAssignOpen(openPick ? null : l.id); setSplitOpen(false); setTechQuery(""); }}
                className="-ml-1 flex items-center gap-1.5 h-8 pl-1 pr-1.5 rounded-lg hover:bg-slate-100">
                {techName}
                <M n="expand_more" c="text-sm text-ink-tertiary" />
              </button>
              )}
              {openPick && !locked && (
                <FloatingMenu anchorSel={`[data-assign-for="${l.id}"]`} onClose={() => setAssignOpen(null)} width={264}>
                  {(() => {
                    const pickTech = (id: string | null) => { patchLine(l.id, { technician_id: id, co_technicians: [] }); setAssignOpen(null); };
                    const q = techQuery.trim().toLowerCase();
                    const list = (emps || []).filter((e) => !q || e.name.toLowerCase().includes(q));
                    const row = "w-full flex items-center gap-2.5 px-2.5 h-9 rounded-lg text-left text-sm hover:bg-slate-50 focus-visible:bg-slate-100 outline-none";
                    const check = <M n="check" c="ml-auto text-primary" />;
                    const first = (id?: string | null) => empName(id).split(" ")[0];
                    return (
                      <div className="text-sm">
                        <div className="px-2.5 pt-1 pb-1.5 text-xs font-semibold text-ink-tertiary">Technician for this line</div>
                        {(emps || []).length > 6 && (
                          <input autoFocus value={techQuery} onChange={(e) => setTechQuery(e.target.value)} placeholder="Search technicians"
                            onKeyDown={(e) => { if (e.key === "Enter" && list[0]) pickTech(list[0].id); }}
                            className="mb-1 w-full h-8 px-2.5 rounded-lg border border-slate-200 bg-slate-50 text-sm outline-none focus:border-primary/50 focus:bg-white" />
                        )}
                        {!q && (
                          <button type="button" onClick={() => pickTech(null)} className={`${row} text-ink-secondary`}>
                            <span className="w-6 h-6 rounded-full border border-dashed border-slate-300 grid place-items-center flex-none"><M n="person_off" c="text-xs text-ink-tertiary" /></span>
                            Unassigned{!l.technician_id && check}
                          </button>
                        )}
                        {list.map((e) => (
                          <button type="button" key={e.id} onClick={() => pickTech(e.id)}
                            className={`${row} ${l.technician_id === e.id && co.length < 2 ? "font-semibold text-ink-primary" : "text-ink-primary"}`}>
                            <Avatar name={e.name} personId={e.id} size={24} />
                            <span className="truncate">{e.name}</span>{l.technician_id === e.id && co.length < 2 && check}
                          </button>
                        ))}
                        {q && list.length === 0 && <p className="px-2.5 py-2 text-ink-tertiary">No technician called “{techQuery}”.</p>}
                        {/* #3/#8 split with a second tech at a chosen ratio — folded away until asked for */}
                        {l.technician_id && !q && (emps || []).length > 1 && (
                          <div className="mt-1 pt-1 border-t border-slate-100">
                            {co.length > 1 && (
                              <div className="flex items-center gap-2 px-2.5 h-9 text-ink-secondary">
                                <M n="group" c="text-ink-tertiary" />
                                <span className="truncate">{co.map((c) => `${first(c.employee_id)} ${Math.round((c.share || 0) * 100)}%`).join(" + ")}</span>
                                <button type="button" onClick={() => { patchLine(l.id, { co_technicians: [] }); setAssignOpen(null); }} className="ml-auto text-[12px] font-semibold text-rose-600 hover:underline">Clear</button>
                              </div>
                            )}
                            <button type="button" onClick={() => setSplitOpen((v) => !v)} aria-expanded={splitOpen} className={`${row} text-ink-secondary`}>
                              <M n="group_add" c="text-lg text-ink-tertiary" />{co.length > 1 ? "Change the split" : "Split the work"}
                              <M n={splitOpen ? "expand_less" : "expand_more"} c="ml-auto text-ink-tertiary" />
                            </button>
                            {splitOpen && (
                              <div className="pb-1">
                                <div className="flex items-center gap-1 px-2.5 py-1.5">
                                  <span className="text-[12px] text-ink-tertiary mr-1">{first(l.technician_id)} gets</span>
                                  {[0.5, 0.6, 0.7].map((r) => (
                                    <button type="button" key={r} onClick={() => setSplitRatio(r)}
                                      className={`hit44 text-[12px] font-semibold px-2 h-7 rounded-md ${splitRatio === r ? "bg-primary text-white" : "bg-slate-100 text-ink-secondary hover:bg-slate-200"}`}>{Math.round(r * 100)}%</button>
                                  ))}
                                </div>
                                {(emps || []).filter((e) => e.id !== l.technician_id).map((e) => (
                                  <button type="button" key={"sp" + e.id} onClick={() => { patchLine(l.id, { co_technicians: [{ employee_id: l.technician_id, share: splitRatio }, { employee_id: e.id, share: Math.round((1 - splitRatio) * 100) / 100 }] }); setAssignOpen(null); }}
                                    className={`${row} text-ink-primary`}>
                                    <Avatar name={e.name} personId={e.id} size={24} />
                                    <span className="truncate">+ {e.name}</span><span className="ml-auto text-[12px] tabular-nums text-ink-tertiary">{Math.round((1 - splitRatio) * 100)}%</span>
                                  </button>
                                ))}
                              </div>
                            )}
                          </div>
                        )}
                      </div>
                    );
                  })()}
                </FloatingMenu>
              )}
            </div>
            {/* #2 booked vs actual — booked reads as text until clicked; the box opens on demand. */}
            {locked ? booked > 0 && <span className="tabular-nums">Booked {hrs(booked)}</span> : bookedEdit === l.id ? (
              <label className="flex items-center gap-1.5 text-xs text-ink-secondary">Booked
                <span className="glass-input h-9 w-20 rounded-xl flex items-center pr-2.5 focus-within:ring-2 focus-within:ring-primary/30">
                  <input type="number" min={0} step={0.25} defaultValue={booked || ""} placeholder="0" aria-label={`Booked hours for ${l.description || "this line"}`} autoFocus
                    onBlur={(e) => { const v = Number(e.target.value || 0); setBookedEdit(null); if (v !== booked) patchLine(l.id, { booked_hours: v }); }}
                    onKeyDown={(e) => { if (e.key === "Enter") (e.target as HTMLInputElement).blur(); }}
                    className="w-full min-w-0 bg-transparent pl-2.5 text-xs font-medium tabular-nums text-ink-primary outline-none [appearance:textfield] [&::-webkit-inner-spin-button]:appearance-none [&::-webkit-outer-spin-button]:appearance-none" />
                  <span className="text-xs text-ink-tertiary shrink-0">h</span>
                </span>
              </label>
            ) : booked > 0 ? (
              <button type="button" onClick={() => setBookedEdit(l.id)} aria-label={`Booked ${hrs(booked)} for ${l.description || "this line"}, change`}
                className="h-8 px-1.5 -mx-1.5 rounded-lg tabular-nums hover:bg-slate-100 hover:text-ink-primary">Booked {hrs(booked)}</button>
            ) : (
              <button type="button" onClick={() => setBookedEdit(l.id)} aria-label={`Set booked hours for ${l.description || "this line"}`}
                className="h-8 px-1.5 -mx-1.5 rounded-lg text-ink-secondary hover:bg-slate-100 hover:text-ink-primary">+ Booked hours</button>
            )}
            {actualH > 0 && <span className="tabular-nums">Actual {hrs(actualH)}</span>}
            {eff !== null && <span className={`tabular-nums text-xs font-semibold px-1.5 py-0.5 rounded-md ${eff >= 100 ? "text-emerald-700 bg-emerald-50" : "text-amber-700 bg-amber-50"}`}>{eff}%</span>}
          </div>
        )}
      </div>
    );
  };

  return (
    <div className="space-y-5">
      {!isEstimate && <PlanBanner orderId={orderId} refreshKey={lines?.length} onChanged={onChanged} />}
      <div className={`${sectionCard} flex flex-wrap items-center gap-3 p-3`}>
        <div role="group" aria-label="Show" className="inline-flex items-center gap-0.5 rounded-xl bg-slate-100 p-0.5">
          {["All", "Services", "Products", "Kits"].map((f) => (
            <button key={f} type="button" aria-pressed={filter === f} onClick={() => setFilter(f)}
              className={`hit44 h-7 px-2.5 rounded-[10px] text-xs font-medium transition ${filter === f ? "bg-white text-ink-primary shadow-sm ring-1 ring-slate-200/70" : "text-ink-secondary hover:text-ink-primary"}`}>{f}{(lines || []).length > 0 && <span className="ml-1 tabular-nums text-ink-tertiary">{countFor(f)}</span>}</button>
          ))}
        </div>
        {/* #4 swimlane toggle */}
        <button type="button" onClick={() => setGroupBy((v) => !v)} title="Group line items by technician"
          aria-pressed={groupBy} className={`hit44 ml-auto flex h-8 items-center gap-1.5 px-2.5 rounded-xl text-xs font-medium border ${groupBy ? "bg-slate-100 text-ink-primary border-slate-300" : "bg-white text-ink-secondary border-slate-200 hover:text-ink-primary"}`}>
          <M n="groups" c="text-xs" />By technician</button>
      </div>

      {/* Time on the job shows in the header timer and General › Time on this job; clock into a line below. */}
      {/* Add a line — margin guardrail (block/warn) applies on save */}
      <div className={`${sectionCard} p-4 space-y-3`}>
        <h4 className="text-sm font-semibold text-ink-primary flex items-center gap-2">{intoKit ? <>Add to kit: {intoKit.name}<button type="button" onClick={() => setIntoKit(null)} className="text-xs font-semibold text-primary hover:underline">Add as a separate item</button></> : "Add service or product"}</h4>
        {taking && !locked ? (
          <div>
            <p className="text-sm font-medium text-ink-primary">{taking.pick.name}</p>
            {taking.serialized
              ? <UnitSerials partId={taking.pick.ref_id} need={1} value={taking.serials} label={taking.pick.name} showBins locationId={locationId} onChange={(serials) => setTaking({ ...taking, serials })} />
              : <BinPicker held={taking.held} picks={taking.picks} qty={pickedQty(taking.picks)} label={taking.pick.name} onChange={(picks) => setTaking({ ...taking, picks })} />}
            <div className="mt-3 flex flex-wrap items-center gap-2">
              <button type="button" onClick={() => addLine(taking.pick, taking.serialized ? [] : taking.picks, taking.serials[0])} disabled={adding || !!takeProblem} className={btnPrimary}>{adding ? "Adding…" : "Add"}</button>
              <button type="button" onClick={() => setTaking(null)} className="h-9 max-sm:h-11 px-3 rounded-xl text-xs font-semibold text-ink-secondary hover:bg-slate-100">Cancel</button>
              {takeProblem && (taking.serialized || !taking.picks.length) && <span className="text-xs text-ink-secondary">{takeProblem}</span>}
            </div>
          </div>
        ) : locked ? (
          <p className="text-xs text-ink-tertiary">{lockNote || "This job can't be changed."}</p>
        ) : custom ? (
          <CustomLineForm orderId={orderId} forItem={tagging ? forItem : ""} kitId={intoKit?.id} onFlash={onFlash} onClose={() => setCustom(false)} onAdded={() => { setCustom(false); setIntoKit(null); onChanged?.(); }} />
        ) : (
          <div className="flex items-center gap-2">
            <div className="flex-1 min-w-0"><CatalogPicker key={filter} deviceId={deviceId} onPick={pickItem}
              type={filter === "Services" ? "service" : filter === "Products" ? "product" : filter === "Kits" ? "bundle" : "all"}
              placeholder={filter === "Services" ? "Search services…" : filter === "Products" ? "Search products…" : filter === "Kits" ? "Search kits…" : "Search services, products and kits…"} /></div>
            {tagging && !intoKit && (
              <TeklySelect value={forItem} onChange={(e) => setForItem(e.target.value)} aria-label="Which item new lines are for"
                className="glass-input h-9 max-w-[180px] px-2 rounded-xl text-xs font-semibold text-ink-primary">
                <option value="">For: whole job</option>{jobItems.map((it) => <option key={it.id} value={it.id}>For: {itemName(it)}</option>)}
              </TeklySelect>
            )}
            {(can("can_add_custom_product") || can("can_add_custom_service")) && (
              <button type="button" onClick={() => setCustom(true)} className="h-9 px-2.5 rounded-xl text-xs font-semibold text-primary hover:bg-primary/5 flex items-center gap-1.5 whitespace-nowrap"><M n="add" c="text-sm" />Custom line</button>
            )}
          </div>
        )}
      </div>

      {!locked && <TogetherChips orderId={orderId} linesKey={(lines || []).map((l) => l.description).join("|")} onFlash={onFlash} onChanged={onChanged} />}
      {shown.length === 0 && <p className="text-xs text-ink-tertiary">{(lines || []).length === 0 ? "No line items yet. Add a service or product above."
        : filter === "Kits" ? "No kits on this job." : `No ${filter.toLowerCase()} on this job.`}</p>}
      {Object.entries(groups).map(([tech, ls], gi) => (
        <div key={tech || "all"} className={`${sectionCard} overflow-hidden`}>
          {groupBy && (
            <div className="bg-slate-50/90 px-4 py-2.5 border-b border-slate-200 flex items-center justify-between">
              <div className="flex items-center gap-2"><span className={`w-2 h-2 rounded-full ${dot[gi % dot.length]}`} /><span className="text-xs font-semibold text-ink-primary">{tech === "Unassigned" || !tech ? "Unassigned" : empName(tech)}</span><span className="text-xs text-ink-tertiary">({ls.length} line items)</span></div>
              {seePrices && <span className="tabular-nums text-xs font-semibold text-ink-primary">Subtotal: {money(ls.reduce((s, l) => s + (l.total || 0), 0))}</span>}
            </div>
          )}
          <div className="divide-y divide-slate-100">
            {groupBy ? ls.map((l) => renderLine(l)) : groupKitLines(ls).map((seg, si) => (
              seg.type === "line" ? renderLine(seg.line)
                : seg.type === "extras" ? <h4 key={`extras-${si}`} className="px-4 pt-4 pb-1.5 text-xs font-medium text-ink-secondary">Other items</h4>
                : <KitGroupHeader key={seg.groupId} orderId={orderId} groupId={seg.groupId} name={seg.name} qty={seg.qty} mode={seg.mode}
                    locked={seg.locked} total={seg.total} count={seg.lines.length} seePrices={seePrices} closed={locked}
                    onChanged={onChanged} onFlash={onFlash} onAddInto={(id) => setIntoKit({ id, name: seg.name })}
                    onRemove={seg.lines.every(canRemove) ? () => removeKit(seg.name, seg.lines) : undefined}>
                    {seg.lines.map((l) => renderLine(l, { name: seg.name, fixed: seg.locked != null }))}
                  </KitGroupHeader>
            ))}
          </div>
        </div>
      ))}

      {!recsLocked && <DeferredWork orderId={orderId} onFlash={onFlash} onChanged={() => { setRecsVersion((v) => v + 1); onChanged?.(); }} />}
      {!recsLocked && <ServiceDue orderId={orderId} onFlash={onFlash} onChanged={() => { setRecsVersion((v) => v + 1); onChanged?.(); }} />}
      <RecommendationsPanel locked={recsLocked} key={recsVersion} orderId={orderId} items={tagging ? jobItems.map((it) => ({ id: it.id, name: itemName(it) })) : []} onFlash={onFlash} onChanged={onChanged} />

      <MarginNote orderId={orderId} refreshKey={total} />
      <div className={`${sectionCard} p-4 space-y-2`}>
        {/* Totals are for the whole job, whatever filter is on. No lines yet but a price on the job
            (agreed at check-in) reads as the quoted price, not a $0 subtotal next to a real total. */}
        {seePrices && (lines || []).length > 0 && <div className="flex justify-between text-xs text-ink-secondary"><span>Subtotal ({(lines || []).length} {(lines || []).length === 1 ? "line" : "lines"})</span><span className="tabular-nums font-semibold text-ink-primary">{money((lines || []).reduce((s, l) => s + (l.total || 0), 0))}</span></div>}
        {/* B4: line totals already carry their tax, so show how much of the total is tax */}
        {seePrices && !!tax && <div className="flex justify-between text-xs text-ink-secondary"><span>Tax included</span><span className="tabular-nums font-semibold text-ink-primary">{money(tax)}</span></div>}
        <div className={`${(lines || []).length ? "pt-2 border-t border-slate-200 " : ""}flex justify-between items-baseline`}><span className="text-sm font-semibold text-ink-primary">{(lines || []).length ? "Total" : "Quoted price"}</span><span className="text-xl font-semibold tracking-tight tabular-nums text-ink-primary">{money(total)}</span></div>
        {!(lines || []).length && !!total && <div className="text-xs text-ink-tertiary">Agreed when the job came in. Add services and parts to build the invoice.</div>}
      </div>
    </div>
  );
}

/* ---- Checklists tab ---- */
const ANSWER: Record<string, string> = { pass: "Pass", fail: "Fail", caution: "Caution", unknown: "Unknown", yes: "Yes", no: "No" };
// A checklist answer as plain words, for the read-only view.
function answerText(kind: string, v: any): string {
  if (v == null || v === "" || (Array.isArray(v) && !v.length)) return "—";
  if (Array.isArray(v)) return v.join(", ");
  if (typeof v === "object") return v.name || "—";   // a picked part or service
  if (kind === "check_result" || kind === "yes_no") return ANSWER[String(v)] || String(v);
  if (kind === "checkbox" || typeof v === "boolean") return v ? "Yes" : "No";
  return String(v);
}
// Without a control the answers show as plain text. lock: why nobody with this role can change them now.
function ChecklistsTab({ orderId, typeId, deviceId, viewOnly = false, lock, onChanged }: {
  orderId: string; typeId?: string; deviceId?: string; viewOnly?: boolean; lock?: string; onChanged?: () => void;
}) {
  const { can } = useMe();
  // H-44 (owner rule, 22 Dec): hide what the role can't do. Each action matches the right the server
  // enforces. Filling in needs only its own right, not "Edit work orders".
  const readOnly = !!lock || !can("can_edit_checklist");
  const mayApply = !lock && !viewOnly && can("can_create_checklist");
  const mayRemove = !lock && !viewOnly && can("can_delete_checklist");
  const [simple, setSimple] = useState<any[]>([]);
  const [cls, setCls] = useState<any[] | null>(null);
  const [templates, setTemplates] = useState<any[]>([]);
  const [pick, setPick] = useState("");
  const [busy, setBusy] = useState(false);
  const loadSimple = () => api.get<any>(`/orders/${orderId}/checklist`).then((r) => setSimple(r.items || [])).catch(() => setSimple([]));
  const load = () => api.get<any>(`/orders/${orderId}/checklists`).then(async (r) => {
    const heads = r.items || r || [];
    // list endpoint returns a summary only; pull each checklist's items for the cards
    const full = await Promise.all(heads.map((h: any) =>
      api.get<any>(`/orders/${orderId}/checklists/${h.id}`).then((d) => ({ ...h, ...d })).catch(() => h)));
    setCls(full);
  }).catch(() => setCls([]));
  useEffect(() => { load(); loadSimple(); }, [orderId]);
  const refresh = async () => { await load(); onChanged?.(); };
  useEffect(() => {
    const q = typeId ? `?type_id=${typeId}` : "";
    api.get<any>(`/checklist-templates${q}`).then((r) => setTemplates(r.items || [])).catch(() => setTemplates([]));
  }, [typeId]);

  async function apply() {
    if (!pick) return; setBusy(true);
    try { await api.post(`/orders/${orderId}/checklists`, { template_id: pick }); setPick(""); await refresh(); }
    catch (e: any) { await alertDialog(e.message || "Could not apply checklist"); }
    finally { setBusy(false); }
  }
  async function fill(cid: string, iid: string, value: any) {
    try { await api.patch(`/orders/${orderId}/checklists/${cid}/items/${iid}`, { value }); await refresh(); }
    catch (e: any) { await alertDialog(e.message || "Could not save"); }
  }
  async function tick(item: any) {
    try { await api.patch(`/orders/${orderId}/checklist/${item.id}`, { done: !item.done }); await loadSimple(); onChanged?.(); }
    catch (e: any) { await alertDialog(e.message || "Could not save"); }
  }
  async function attach(cid: string, item: any, files: FileList | null) {
    if (!files?.length) return;
    try {
      const ids: string[] = [...(item.file_ids || [])];
      for (const f of Array.from(files)) {
        const data = await fileForUpload(f);
        const r = await api.post<any>("/media", { data, name: f.name, mime: dataUrlMime(data, f.type) });
        ids.push(r.id);
      }
      await api.patch(`/orders/${orderId}/checklists/${cid}/items/${item.id}`, { file_ids: ids });
      await refresh();
    } catch (e: any) { await alertDialog(e.message || "Upload failed (file may be too large)"); }
  }
  async function detach(cid: string, item: any, id: string) {
    try { await api.patch(`/orders/${orderId}/checklists/${cid}/items/${item.id}`, { file_ids: (item.file_ids || []).filter((x: string) => x !== id) }); await refresh(); }
    catch (e: any) { await alertDialog(e.message || "Could not remove the file"); }
  }
  async function removeCl(cid: string) {
    if (!(await confirmDialog("Remove this checklist from the job? Ticks on it are lost.", { title: "Remove checklist?", danger: true, confirmLabel: "Remove checklist" }))) return;
    try { await api.del(`/orders/${orderId}/checklists/${cid}`); await refresh(); }
    catch (e: any) { await alertDialog(e.message || "Could not remove the checklist"); }
  }

  // Result choices as a soft-tint segmented control: the chosen value takes its own tint.
  const CHECK = [["pass", "Pass", "bg-emerald-50 text-emerald-700 ring-emerald-200"], ["fail", "Fail", "bg-rose-50 text-rose-700 ring-rose-200"], ["caution", "Caution", "bg-amber-50 text-amber-700 ring-amber-200"], ["unknown", "Unknown", "bg-slate-100 text-ink-secondary ring-slate-200"]] as const;
  const segCls = (on: boolean, tone: string) => `px-2.5 py-1 rounded-md text-xs font-semibold transition-colors ${on ? `${tone} ring-1 ring-inset shadow-2xs` : "text-ink-secondary hover:text-ink-primary"}`;

  // Pressing the chosen answer again clears it.
  const choose = (cid: string, i: any, val: string) => fill(cid, i.id, String(i.value) === val ? null : val);
  // One card's top: ring, name and how many are done.
  const cardTop = (title: string, items: any[], action?: React.ReactNode) => {
    const done = items.filter((i) => i.done).length; const pct = items.length ? Math.round((done / items.length) * 100) : 0;
    return (
      <div className="flex items-center justify-between border-b border-slate-100 pb-2">
        <div className="flex items-center gap-2.5 min-w-0"><ProgressRing pct={pct} size={28} label={false} /><div className="min-w-0"><h4 className="text-sm font-semibold text-ink-primary truncate">{title}</h4><p className="text-xs text-ink-tertiary tabular-nums">{done} of {items.length} done</p></div></div>
        <div className="flex items-center gap-2"><span className={`text-xs font-semibold tabular-nums ${pct === 100 ? "text-emerald-700" : "text-ink-tertiary"}`}>{pct}%</span>{action}</div>
      </div>
    );
  };
  const rowCls = (done: boolean) => `p-2.5 rounded-lg border ${done ? "bg-emerald-50/60 border-emerald-100" : "bg-slate-50 border-slate-200"}`;

  return (
    <div className="space-y-5">
      {lock && (can("can_edit_checklist") || can("can_create_checklist") || can("can_delete_checklist")) && <p className="text-xs text-ink-tertiary">{lock}</p>}
      {/* Apply a template */}
      {mayApply && <Section title="Apply a checklist" icon="fact_check">
        {templates.length ? (
          <div className="flex flex-wrap items-center gap-2">
            <TeklySelect value={pick} onChange={(e) => setPick(e.target.value)} aria-label="Checklist template" className={`${houseInput} flex-1 min-w-[200px]`}>
              <option value="">Choose a template…</option>
              {templates.map((t) => <option key={t.id} value={t.id}>{t.name}</option>)}
            </TeklySelect>
            <button onClick={apply} disabled={!pick || busy} className={btnPrimary}>Apply</button>
          </div>
        ) : (
          <EmptyState size="inline" title={<>
            No checklist templates yet. <Link to="/settings?section=checklists" className="font-semibold text-primary hover:underline">Create one in Settings › Checklists</Link>
          </>} />
        )}
      </Section>}

      {cls === null && <p className="text-xs text-ink-tertiary">Loading checklists…</p>}
      {cls?.length === 0 && !simple.length && <EmptyState size="inline" title="No checklists on this job yet." />}
      {cls?.map((c: any) => {
        const items = c.items || [];
        return (
          <div key={c.id} className={`${sectionCard} p-4 space-y-3.5`}>
            {cardTop(c.title || c.name || "Checklist", items, mayRemove && <button aria-label="Remove" onClick={() => removeCl(c.id)} title="Remove" className="w-7 h-7 rounded-lg grid place-items-center text-ink-tertiary hover:text-rose-600 hover:bg-rose-50"><M n="delete" c="text-sm" /></button>)}
            <div className="space-y-2 text-xs font-medium text-ink-primary">
              {items.map((i: any) => {
                const v = i.value;
                return (
                  <div key={i.id} className={rowCls(i.done)}>
                    <div className="flex items-center justify-between gap-2">
                      <span className="flex items-center gap-1.5">{i.label}{i.required && <span className="text-rose-500">*</span>}</span>
                      {readOnly && <span className="text-sm font-semibold text-ink-primary text-right">{i.field_kind === "file" && i.file_ids?.length ? "Added" : answerText(i.field_kind, v)}</span>}
                      {!readOnly && i.field_kind === "check_result" && (
                        <div role="group" aria-label={`${i.label} result`} className="inline-flex gap-0.5 p-0.5 rounded-lg bg-white border border-slate-200 flex-shrink-0">{CHECK.map(([val, lbl, tone]) => (
                          <button key={val} aria-pressed={String(v) === val} onClick={() => choose(c.id, i, val)} className={segCls(String(v) === val, tone)}>{lbl}</button>
                        ))}</div>
                      )}
                      {!readOnly && i.field_kind === "yes_no" && (
                        <div role="group" aria-label={`${i.label} answer`} className="inline-flex gap-0.5 p-0.5 rounded-lg bg-white border border-slate-200 flex-shrink-0">{[["yes", "Yes"], ["no", "No"]].map(([val, lbl]) => (
                          <button key={val} aria-pressed={String(v) === val} onClick={() => choose(c.id, i, val)} className={segCls(String(v) === val, "bg-primary/10 text-primary ring-primary/30")}>{lbl}</button>
                        ))}</div>
                      )}
                    </div>
                    {!readOnly && i.field_kind === "date" && (
                      <DateField className="mt-2 w-48" value={String(v ?? "")} onChange={(d) => d !== (v ?? "") && fill(c.id, i.id, d)} label={i.label || "Date"} />
                    )}
                    {!readOnly && ["text", "textarea", "number"].includes(i.field_kind) && (
                      <input type={i.field_kind === "number" ? "number" : "text"} defaultValue={v ?? ""} onBlur={(e) => e.target.value !== (v ?? "") && fill(c.id, i.id, e.target.value)}
                        aria-label={i.label} className={`${houseInput} w-full mt-2`} placeholder="Enter value…" />
                    )}
                    {/* Templates save "dropdown" (pick one) and "multiselect" (pick several); older ones "select". */}
                    {!readOnly && (i.field_kind === "select" || i.field_kind === "dropdown") && (
                      <TeklySelect aria-label={i.label} value={v ?? ""} onChange={(e) => fill(c.id, i.id, e.target.value)} className={`${houseInput} w-full mt-2`}>
                        <option value="">Choose…</option>{(i.options || []).map((o: string) => <option key={o} value={o}>{o}</option>)}
                      </TeklySelect>
                    )}
                    {!readOnly && i.field_kind === "multiselect" && (
                      <div role="group" aria-label={`${i.label} options`} className="flex flex-wrap gap-1.5 mt-2">
                        {(i.options || []).map((o: string) => {
                          const picked: string[] = Array.isArray(v) ? v : [];
                          const on = picked.includes(o);
                          return (
                            <button key={o} type="button" aria-pressed={on}
                              onClick={() => fill(c.id, i.id, on ? picked.filter((x) => x !== o) : [...picked, o])}
                              className={`hit44 inline-flex items-center gap-1 whitespace-nowrap px-2.5 py-1 rounded-full text-xs font-medium border transition-colors ${on ? "bg-primary/10 text-primary border-primary/30" : "bg-white text-ink-secondary border-slate-200 hover:text-ink-primary"}`}>
                              {on && <M n="check" c="text-xs" />}{o}
                            </button>
                          );
                        })}
                      </div>
                    )}
                    {!readOnly && i.field_kind === "catalog_pick" && (v ? (
                      <div className="flex items-center gap-2 mt-2">
                        <span className="min-w-0 truncate text-sm font-semibold text-ink-primary">{answerText(i.field_kind, v)}</span>
                        <button type="button" onClick={() => fill(c.id, i.id, null)} aria-label={`Clear ${i.label}`} title="Clear" className="hit44 w-7 h-7 flex-shrink-0 rounded-lg grid place-items-center text-ink-tertiary hover:text-rose-600 hover:bg-rose-50"><M n="close" c="text-sm" /></button>
                      </div>
                    ) : (
                      <div className="mt-2">
                        <CatalogPicker kits={false} deviceId={deviceId} label={i.label} placeholder="Search parts and services…"
                          onPick={(p) => fill(c.id, i.id, { kind: p.kind, ref_id: p.ref_id })} />
                      </div>
                    ))}
                    {/* Attachments — photos / files / videos (like Orderry) */}
                    {(!readOnly || (i.file_ids || []).length > 0) && <div className="flex flex-wrap items-center gap-3 mt-2 pt-1">
                      {(i.file_ids || []).map((fid: string) => (
                        <span key={fid} className="relative group">
                          <AuthedImage src={`/api/media/${fid}`} alt="attachment" onClick={() => openAuthedDoc(`/api/media/${fid}`)} className="w-12 h-12 rounded-lg object-cover border border-slate-200 bg-slate-100 cursor-pointer" />
                          {!readOnly && <button onClick={() => detach(c.id, i, fid)} aria-label="Remove attachment" title="Remove" className="absolute -top-2 -right-2 w-6 h-6 rounded-full bg-white text-ink-secondary border border-slate-200 shadow-sm grid place-items-center hover:text-rose-600 hover:border-rose-200"><M n="close" c="text-sm" /></button>}
                        </span>
                      ))}
                      {!readOnly && <label className="flex items-center gap-1 text-xs font-semibold text-primary cursor-pointer px-2 py-1 rounded-lg border border-dashed border-slate-300 hover:bg-slate-50">
                        <M n="attach_file" c="text-sm" />Attach
                        <input type="file" multiple accept="image/*,video/*,application/pdf" className="hidden" onChange={(e) => { attach(c.id, i, e.target.files); e.currentTarget.value = ""; }} />
                      </label>}
                    </div>}
                  </div>
                );
              })}
            </div>
          </div>
        );
      })}
      {/* The older simple list, still filled by the phone apps: its required items hold up closing too. */}
      {simple.length > 0 && (
        <div className={`${sectionCard} p-4 space-y-3.5`}>
          {cardTop(SIMPLE_LIST, simple)}
          <div className="space-y-2 text-xs font-medium text-ink-primary">
            {simple.map((i) => {
              const label = <span>{i.label}{i.required && <span className="text-rose-500 ml-1.5">*</span>}</span>;
              return readOnly ? (
                <div key={i.id} className={`${rowCls(i.done)} flex items-center justify-between gap-2`}>{label}<span className="text-sm font-semibold text-ink-primary">{i.done ? "Done" : "Not done"}</span></div>
              ) : (
                <label key={i.id} className={`${rowCls(i.done)} hit44 flex items-center gap-2.5 cursor-pointer`}>
                  <input type="checkbox" checked={i.done} onChange={() => tick(i)} className="h-4 w-4 flex-shrink-0 accent-primary" />{label}
                </label>
              );
            })}
          </div>
        </div>
      )}
    </div>
  );
}
