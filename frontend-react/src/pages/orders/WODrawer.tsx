import { clockChanged, pauseJob, startJob } from "../../lib/jobClock";
import { askCancelReason, droppedStatus } from "../../lib/cancelReason";
import Drawer from "../../components/Drawer";
import ProfitLine from "./ProfitLine";
import { ReadyWhy } from "../../components/sense/Sense";
import PartsPOPanel from "./PartsPOPanel";
import ServicesTab from "./work/ServicesTab";
import { isLabour, type Line } from "./work/line";
import { minutesText, useLabor } from "./work/clock";
import JobTimer, { TimeSoFar } from "./work/JobTimer";
import LineClock from "./work/LineClock";
import { itemName, type JobItem } from "./jobItems";
import AddItem, { type AddDraft } from "./AddItem";
import PrintLabels from "./PrintLabels";
import { PartArrivedBanner, usePartArrival } from "./PartArrived";
import { useEffect, useMemo, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import Section from "../../components/Section";
import ActivityPanel, { newActivityDraft, unsavedActivity } from "./ActivityPanel";
import KnowNotes, { KnowMark, closeKnow, knowCount, knowText, newKnowDraft, type Comeback } from "./KnowNotes";
import { newDraft, useDraft, type Draft } from "../../lib/draft";
import BillingTab from "./BillingTab";
import ChecklistsTab, { ChecklistLine, newCheckDrafts, useChecklists } from "./ChecklistsTab";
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
import DateField from "../../components/DateField";
import PrintMenu from "./PrintMenu";
import { autoPrintIfClosed } from "../../lib/autoPrint";
import { Order, deviceName, money } from "./types";
import SuggestedTechs from "./SuggestedTechs";
import { Avatar, dueText } from "./look";
import { api, idempotencyKey, openAuthedDoc } from "../../api/client";
import { dataUrlMime, fileForUpload } from "../../lib/media";
import { confirmDialog, promptDialog } from "../../lib/dialog";
import AuthedImage from "../../components/AuthedImage";
import ClientDrawer from "./ClientDrawer";
import CustomerBox, { type Kept } from "../../components/CustomerBox";
import { contactsServer, refusalOf } from "../../components/customerBox/server";
import { jobLabels, type ItemLabel } from "../../lib/itemSticker";
import { jobCustomer } from "./jobCustomer";
import AssetDrawer from "./AssetDrawer";
import { useMe, hasFeature } from "../../context/Me";
import { useAssets } from "../../hooks/useAssets";
import StatusControl, { type FullStatus } from "../../components/StatusControl";
import { escapeHtml, printHtmlInFrame } from "../../lib/safeHtml";
import JobCardFields from "../../components/JobCardFields";
import EstimateTerms, { startRevision } from "./EstimateTerms";
import JobTasks from "./JobTasks";
import { loadFailed, saveFailed } from "../../lib/notice";
import { jobTypeLabel, type WOTypeRef } from "./jobType";
import TeamNotes from "../../components/TeamNotes";
import SourceField, { describeSource } from "../../components/SourceField";
import { hueText } from "../../lib/tint";
import { fmtDay } from "../../lib/serverTime";
import { rememberJob } from "../../lib/recentJob";
import { hasPasscode as canHaveCode, tradeFields, useItemTerms } from "../../lib/itemForm";
import { numberWord, useTerminology } from "../../lib/useTerminology";
import { isStaleOrder, patchOrderHeader, rememberOrderVersion } from "./orderVersion";

type Emp = { id: string; name: string; in_managers?: boolean; in_assignees?: boolean };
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
  const [noJob, setNoJob] = useState(false);     // the last load failed
  // Quick add (Tasks) offers the job you just looked at as a one-tap link: remember it here.
  const devName = [d.device?.brand, d.device?.model].filter(Boolean).join(" ") || null;
  useEffect(() => {
    rememberJob(me?.id, { id: d.id, number: d.order_number || null, client: d.client?.name || null, device: devName });
  }, [me?.id, d.id, d.order_number, d.client?.name, devName]);
  const [statuses, setStatuses] = useState<FullStatus[]>([]);
  // Edits that only save on an explicit button (notes, watch-outs) register here while
  // unsaved, so "Save and close" can save them and a plain close can warn first.
  const customerWaits = useRef(false);     // typed in and closed again: never added by Save and close
  const customerDraft = useRef<Kept | null>(null);     // a new customer half typed in, while another tab is open
  const pending = useRef(new Map<string, () => Promise<boolean>>());
  const setPending = (key: string, save: (() => Promise<boolean>) | null) => { if (save) pending.current.set(key, save); else pending.current.delete(key); };
  // What is being typed on this job, kept here so a tab change, a fold or a narrower window never loses it.
  const [drafts] = useState(() => ({ activity: newActivityDraft(), team: newDraft({ text: "" }), know: newKnowDraft(), bench: newDraft<BenchDraft>({}), checks: newCheckDrafts(), item: { typed: null, err: null, body: "", key: "" } as AddDraft }));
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
  const { labor, at: laborAt, load: loadLabor } = useLabor(order.id, activityKey);   // who's timing this job, per person and line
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
  // A warning (e.g. "saved, but not sent: set up text messages") stays up longer than a plain "Saved".
  const flash: Flash = (m, tone) => {
    setToast({ m, tone });
    if (toastTimer.current) clearTimeout(toastTimer.current);
    toastTimer.current = setTimeout(() => setToast(null), tone ? 6000 : 2200);
  };

  // WO-03: the job's version (updated_at) comes with every load; header saves send it back.
  const fetchJob = () => api.get<Detail>(`/orders/${order.id}`)
    .then((x) => { rememberOrderVersion(order.id, (x as any)?.updated_at); setD(x); return x; }).catch((e) => { setNoJob(true); loadFailed("the job")(e); return undefined; });
  const reload = () => { bump(); return fetchJob(); };
  // A header save refused because someone else saved the job first (409 stale_order): say so, and
  // show their version. Returns true when it handled the error.
  const staleReload = (e: any) => { if (!isStaleOrder(e)) return false; flash(e.message, "warn"); void reload(); return true; };
  useEffect(() => { void fetchJob(); }, [order.id]);
  // 144bl Comeback Shield: flag a device that's back soon after a prior visit (gated by role).
  const [comeback, setComeback] = useState<Comeback | null>(null);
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
      setGate(null); flash("Status updated"); void autoPrintIfClosed(order.id, r); onChanged?.(); reload();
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
    const why = await promptDialog(`Start a new job that carries on from ${d.order_number}? It keeps the customer${d.device?.id || assets ? ", device" : ""} and job details, and the two jobs are linked.`,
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
    if (!(await leaveDrafts(customerWaits.current))) return;
    setSaving(true);
    try {
      for (const save of [...pending.current.values()]) if (!(await save())) return;   // stay open on a failed save
      onChanged?.(); onClose();
    } finally { setSaving(false); }
  }
  async function mayLeave() {
    await Promise.all(drafts.checks.sending.values());   // a checklist answer saves as its box is left: wait and see
    return leaveDrafts(pending.current.size > 0 || customerWaits.current);
  }
  async function tryClose() { if (await mayLeave()) onClose(); }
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
  // The job's clocks: the timer in the header and one on each line of work. Another running job
  // follows the shop's setting (lib/jobClock).
  const [clocking, setClocking] = useState(false);
  async function clock(fn: () => Promise<string | null>, failed: string) {
    setClocking(true);
    try { const m = await fn(); if (m) { flash(m); void fetchJob(); } }      // stopping can add a labour line to the job
    catch (e: any) { flash(e.message || failed); void loadLabor(); }
    finally { setClocking(false); }
  }
  const lineName = (l?: Line) => l?.description || "this line";
  const startTimer = (l?: Line) => clock(() => startJob({ order_id: order.id, order_line_id: l?.id || null }, l ? lineName(l) : woNum), "Couldn't start the timer");
  const pauseTimer = (l: Line, entryIds: string[]) => clock(async () => { for (const id of entryIds) await pauseJob(id); return `Paused ${lineName(l)}`; }, "Couldn't pause the timer");
  const stopTimer = (entryIds: string[], done: string) => clock(async () => {
    try { for (const id of entryIds) await api.post(`/timeclock/entries/${id}/stop`, {}); } finally { clockChanged(); }
    return done;
  }, "Couldn't stop the timer");
  const byEmp = labor?.by_employee || [];
  const people = labor?.people || [];
  const canClock = can("can_edit_tickets") && hasFeature(me, "time_clock") && me?.clock_wo_enabled !== false;
  // A line the shop bills from tracked time is that time already: it has no clock of its own.
  const tracked = new Set((labor?.entries || []).map((e) => e.id));
  const timed = (l: Line) => isLabour(l) && !(l.ref_id && tracked.has(l.ref_id));
  const lineClock = (l: Line) => timed(l) && labor ? (
    <LineClock name={lineName(l)} people={people.filter((p) => p.order_line_id === l.id)} at={laborAt} booked={Number(l.booked_hours || 0)} me={me?.id}
      canClock={canClock} busy={clocking} onStart={() => startTimer(l)} onPause={(ids) => pauseTimer(l, ids)} onStop={(ids) => stopTimer(ids, `Clocked out of ${lineName(l)}`)} />
  ) : null;
  async function printWO() {
    const css = `body{font-family:Inter,system-ui,sans-serif;margin:0;color:#14213f}.s{padding:22px;page-break-after:always}.s:last-child{page-break-after:auto}h1{font-size:16px;margin:0 0 4px}.k{font-size:10px;font-weight:800;text-transform:uppercase;color:#9aa7c4;letter-spacing:.05em;margin-top:12px}.v{font-size:14px;font-weight:600}.n{font-size:22px;font-weight:800;font-family:monospace}hr{border:none;border-top:1px dashed #c9d3ea;margin:12px 0}.b{margin-top:12px}.b svg{max-width:100%;height:auto}.c{display:flex;align-items:center;gap:12px;margin-top:14px}.q svg{display:block;width:21mm;height:21mm}`;
    const head = `<h1>${escapeHtml(me?.org_name || "Teckli")}</h1>`;   // the shop's own name on its stickers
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
    // Each item's own code as well, so a scan can open that item or the job.
    let own: Record<string, ItemLabel> = {};
    if (items.length > 1) try { own = Object.fromEntries((await jobLabels(order.id)).items.map((l) => [l.id, l])); } catch { /* a role that can't look items up: the job's code only */ }
    const codes = (it: JobItem) => { const l = own[it.id]; return l?.code ? `<div class="c"><div class="q">${l.code}</div><div><div class="k" style="margin-top:0">This item</div><div class="v">${escapeHtml(l.number)}</div></div></div>${code && `<div class="k">Work order</div>${code}`}` : code; };
    const stickers = items.length > 1
      ? items.map((it, i) => `<div class="s">${head}<div class="n">${escapeHtml(woNum)}-${i + 1}</div><div class="v">Item ${i + 1} of ${items.length}</div><hr/>
          ${client}
          <div class="k">Item</div><div class="v">${escapeHtml(itemName(it))}${it.asset?.serial ? " · SN " + escapeHtml(it.asset.serial) : ""}</div>
          ${field("Problem", it.complaint || (it.is_primary ? d.complaint : ""))}
          ${it.collected_at ? field("Collected", "Yes") : ""}${codes(it)}</div>`).join("")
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

  const jobNumber = d.order_number || order.order_number;     // a job opened from a link has none until it has loaded
  const woNum = jobNumber || "this job";
  const urgent = (d.priority ?? 0) >= 1;
  const c = d.client || {}; const dev = d.device || {};
  const hasDevice = !!dev.id;
  // A garment, a watch or a ring is spoken of in its own trade's words, and shows that trade's details.
  const term = useTerminology(), itemTerm = useItemTerms(dev.id ? dev.template_key : null);
  const itemWord = itemTerm.form ? (dev.asset_type || itemTerm.asset).toLowerCase() : "device";
  const codeFits = canHaveCode(itemTerm.form, dev.asset_type);
  const itemFacts = tradeFields(itemTerm.form, dev.asset_type, dev.custom_data || undefined, null).filter((f) => String(dev.custom_data?.[f.key] ?? "").trim());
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
  const assets = useAssets();
  const canOpenAsset = can("can_view_asset_info") && assets;
  const itemCard = hasDevice || assets;    // a shop that keeps no items still sees the one a job already has
  const canArchive = can("can_delete_orders") || can("can_delete_tickets");
  const showTiming = !!timing && !timing.is_terminal && (timing.stalled || timing.typical_min != null || !!timing.predicted_ready_at);
  // What to know before starting (back soon after an earlier job, notes on the customer and the item) is
  // pinned in the Activity. Editing opens it there, wherever the job is being read.
  const [reveal, setReveal] = useState(0);
  const editKnow = () => { drafts.know.set({ open: true, fresh: true }); setReveal((n) => n + 1); if (!wide) setTab("activity"); };
  const saved = { asset: d.device?.watch_out || "", customer: d.client?.watch_out || "" };
  const typedKnow = useDraft(drafts.know, (k) => (k.asset !== null && k.asset !== saved.asset) || (k.customer !== null && k.customer !== saved.customer));
  async function saveKnow() {
    const { asset, customer } = drafts.know.get();
    drafts.know.set({ busy: true });
    try {
      if (d.client?.id && customer !== null && customer !== saved.customer) await api.patch(`/clients/${d.client.id}`, { watch_out: customer.trim() || null });
      if (d.device?.id && asset !== null && asset !== saved.asset) await api.put(`/assets/${d.device.id}`, { watch_out: asset.trim() || null });
      closeKnow(drafts.know); flash("Saved"); void reload(); return true;
    } catch (e: any) { flash(e.message || "That didn't save. Try again."); return false; }
    finally { drafts.know.set({ busy: false }); }
  }
  useEffect(() => { setPending("know", typedKnow ? saveKnow : null); });
  // Words typed about one customer or item are never saved on another.
  useEffect(() => { drafts.know.set({ customer: null }); }, [drafts, d.client?.id]);
  useEffect(() => { drafts.know.set({ asset: null }); }, [drafts, d.device?.id]);
  async function openEarlier() { if (await mayLeave()) { onClose(); nav(`/orders?open=${comeback!.prior_order_id}`); } }
  const toKnow = knowCount(comeback, d.device, d.client);
  const know = {
    mark: toKnow ? knowText(toKnow) : undefined, reveal,
    notes: (touch: boolean) => <KnowNotes comeback={comeback} asset={d.device} customer={d.client} draft={drafts.know} readOnly={viewOnly} touch={touch}
      onEdit={editKnow} onSave={saveKnow} onOpenJob={comeback?.prior_order_id ? () => void openEarlier() : undefined} />,
  };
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
  const shown: Tab = tab === "activity" && wide ? "general" : tab;   // beside the job there is no Activity tab
  const markInTags = !wide && toKnow > 0 && shown !== "activity";    // "2 to know" after the tags, which never scroll away; said once, so the tab says it only while open
  // The button goes once Activity is open, so the keyboard carries on from the tab.
  const openKnow = () => { setTab("activity"); requestAnimationFrame(() => document.getElementById("tab-activity")?.focus()); };
  const ALL_TABS: { id: Tab; label: string; sub?: string; warn?: string; mark?: { text: string; say: string } }[] = [
    { id: "general", label: "Details", sub: !c.id ? "No customer yet" : `Customer${itemCard ? `, ${!itemTerm.form ? "asset" : wide || phone ? itemTerm.asset.toLowerCase() : "item"}` : ""}${(wide || !itemCard) && !(itemCard && itemTerm.form) ? ", notes" : ""}` },
    { id: "services", label: "Work & parts", sub: lineCount ? `${plural(lineCount, "item")}${onOrder ? `, ${onOrder} on order` : ""}` : "Nothing yet" },
    { id: "checklists", label: "Checklists", sub: checks === null ? undefined : checkTotal ? `${checkDone} of ${checkTotal} done` : checks.length ? plural(checks.length, "checklist") : "None yet", warn: d.checklists_pending ? "a required check isn't done" : undefined },
    { id: "invoices", label: "Billing", warn: owedNow ? "still to pay" : undefined, sub: owedNow && Number(d.job_due) > 0.004 ? `${money(d.job_due || 0)} due`
      : paidHere === null ? (owedNow ? "Still to pay" : undefined) : paidHere > 0.004 ? `${money(paidHere)} paid` : "Nothing paid yet" },
    ...(wide ? [] : [{ id: "activity" as Tab, label: "Activity", sub: turn, mark: toKnow && !markInTags ? { text: knowText(toKnow), say: "about this job" } : undefined }]),
  ];
  const TABS = ALL_TABS.filter((t) => t.id !== "invoices" || can("can_view_invoices_tab"));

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
              : <Fact first label="Time so far"><TimeSoFar total={labor?.total_seconds || 0} people={people} at={laborAt} /></Fact>}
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
        {(gate || showTiming || hasArrival) && (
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
      aside={wide ? <ActivityPanel orderId={order.id} layout="rail" draft={drafts.activity} know={know} refreshKey={activityKey} onChanged={() => { void fetchJob(); }} /> : undefined}
      header={<>

        {/* A thin edge in the job's own status colour (from Settings) says where it stands at a glance;
            the status name stays in the header too, so colour is never the only signal. */}
        <div aria-hidden="true" className="h-[3px] shrink-0" style={{ background: statuses.find((st) => st.key === d.status)?.color || "#64748b" }} />
        <header className={`relative z-20 shrink-0 bg-white pt-5 ${SHEET}`}>
          <div className="flex items-start justify-between gap-3 max-sm:flex-wrap max-sm:items-center max-sm:gap-y-2.5">
          <div className="flex min-w-0 flex-wrap items-center gap-x-2.5 gap-y-2 max-sm:contents">
            <h2 className="whitespace-nowrap text-[22px] font-semibold leading-8 tracking-tight tabular-nums text-ink-primary">{jobNumber || (noJob ? "Work order" : <><span className="sr-only">Loading work order</span><span aria-hidden="true" className="sk my-1.5 block h-5 w-[108px]" /></>)}</h2>
            <div className="flex min-w-0 flex-wrap items-center gap-2 max-sm:order-last max-sm:w-full">
              {viewOnly ? <StatusPill statuses={statuses} currentKey={d.status} /> : (
                <StatusControl look="tag" statuses={statuses} currentKey={d.status} elapsedMin={timing?.elapsed_min}
                  isEstimate={isEst} onChange={changeStatus} closedLock={closedLock} />
              )}
              {urgent && <span className={`${TAG} bg-rose-100 text-rose-800`}>{(d.priority ?? 0) >= 2 ? "Urgent" : "High priority"}</span>}
              {!!(d as any).estimate_approved_at && <span className={`${TAG} bg-emerald-50 text-emerald-700`}><M n="check" c="text-sm" />Customer approved</span>}
              {!viewOnly && incomingPo.length > 0 && (
                <button type="button" onClick={() => setPartsOpen(true)} title={incomingPo.map((p) => `${p.po_number || "On order"}: ${p.parts.map((x) => `${x.part} ×${x.outstanding}`).join(", ")}`).join("\n")}
                  className={`hit44 ${TAG} bg-amber-50 text-amber-800 hover:bg-amber-100`}>Waiting on parts</button>
              )}
              {viewOnly ? <ReadOnlyTags orderId={order.id} /> : <TagChips look="tag" entityType="order" entityId={order.id} />}
              {markInTags && <KnowMark text={knowText(toKnow)} onOpen={openKnow} />}
            </div>
          </div>
          <div className="flex shrink-0 items-center gap-2.5 max-sm:ml-auto">
            {/* The job timer: reachable on every tab. */}
            {canClock && !isEst && <JobTimer orderId={order.id} people={people} at={laborAt} me={me?.id} lines={((d.lines || []) as Line[]).filter(timed)} busy={clocking}
              onStart={startTimer} onStop={(ids) => stopTimer(ids, "Timer stopped")} />}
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
                        <span className="block text-xs text-ink-tertiary">A new job for the same customer{itemCard ? " and device" : ""}</span>
                      </span>
                    </button>
                  )}
                  {!viewOnly && (d.device?.id || d.client?.id) && (
                    <button role="menuitem" type="button" onClick={() => { setMenuOpen(false); editKnow(); }} className={menuRow}>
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
            <PrintMenu key={order.id} short={phone} orderId={order.id} status={d.status} canInvoices={!!me && can("can_view_invoices") && can("can_view_invoices_tab")} onSticker={printWO}
              onItemised={hasKit && can("can_print_itemised_copy") ? printItemised : undefined} itemisedType={isEst ? "estimate" : "work_order"}
              onPrinted={estPrinted}
              autoPrint={isEst ? undefined : { canChange: can("can_manage_settings") }} onError={flash} />
            {!viewOnly && <button onClick={() => setSigOpen(true)} aria-label={d.signature ? "Sign again" : "Customer signature"} className={btnSecondary}><M n="draw" c="text-base text-ink-tertiary" />{d.signature ? "Sign again" : phone ? "Signature" : "Customer signature"}</button>}
          </div>
      </>}>
        {phone && lead}
        <div ref={bodyRef} className={`form-sheet min-h-full ${SHEET} ${shown === "activity" ? "" : "pb-6 pt-6"}`}>
          {shown === "general" && (<>
            <div className={`grid items-start gap-6 max-sm:gap-4 ${customerWide || !itemCard ? "" : "sm:grid-cols-2"}`}>
              <CustomerBox frame="card" customer={c.id ? { id: String(c.id), name: c.name || "Customer", phone: c.phone, email: c.email } : null}
                canEdit={!viewOnly} canCreate={can("can_create_clients")} infoHidden={infoHidden} server={contactsServer} job={customerJob}
                onChanged={async (_c, how) => { await reload(); onChanged?.(); flash(how.added ? "Customer added" : "Customer changed"); }}
                onStale={async () => { await reload(); }} onOpenContact={canOpenClient ? () => setSub("client") : undefined}
                onOpen={{ billing: can("can_view_invoices_tab") ? () => setTab("invoices") : undefined, work: () => setTab("services") }}
                store={customerDraft} onPending={(f, waits) => { customerWaits.current = waits; setPending("customer", f && (async () => { const ok = await f(); if (!ok) { setTab("general"); flash("The new customer isn't on this job yet."); } return ok; })); }}
                money={moneyLine} onWide={setCustomerWide} focusSignal={customerFocus} />
              {!customerWide && itemCard && (
                <section aria-label={itemTerm.form ? itemTerm.asset : "Asset"} className="min-w-0 rounded-lg bg-white p-4 shadow-control">
                  <div className="flex items-start justify-between gap-3">
                    <h3 className="text-label text-ink-tertiary">{itemTerm.form ? itemTerm.asset : "Asset"}</h3>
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
                    {dev.serial && <p className="mt-1 break-all text-sm text-ink-secondary">{numberWord(dev, term)} {dev.serial}</p>}
                    {dev.imei && <p className="mt-1 break-all text-sm text-ink-secondary">IMEI {dev.imei}</p>}
                    {itemFacts.length > 0 && <dl aria-label="Details" className="mt-3 grid grid-cols-2 gap-x-4 gap-y-2">
                      {itemFacts.map((f) => <div key={f.key} className={f.type === "textarea" ? "col-span-2" : "min-w-0"}><dt className="text-label text-ink-tertiary">{f.label}</dt><dd className="break-words text-sm text-ink-primary">{f.type === "date" ? fmtDay(dev.custom_data?.[f.key]) : f.key === "declared_value" && Number(dev.custom_data?.[f.key]) ? money(Number(dev.custom_data?.[f.key])) : String(dev.custom_data?.[f.key])}</dd></div>)}
                    </dl>}
                    {(dev.has_passcode || codeFits) && <DevicePasscode noun={itemTerm.form ? dev.asset_type : undefined} assetId={String(dev.id)} hasPasscode={!!dev.has_passcode} readOnly={viewOnly} onFlash={flash} onChanged={passcodeChanged} />}
                  </>) : (<>
                    <p className="mt-1 text-base font-semibold text-ink-primary">No {itemWord} on this job</p>
                    <p className="mt-1 text-sm text-ink-secondary">{itemTerm.form ? "Estimates can do without one." : "Estimates and non-device jobs don't need one."}</p>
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
            <JobItems kept={drafts.item} onPending={(f) => setPending("item", f && (async () => { const ok = await f(); if (!ok) setTab("general"); return ok; }))} orderId={order.id} client={c.id ? { id: c.id, name: c.name } : null} readOnly={viewOnly} onFlash={flash} onChanged={reload} />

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
                      {byEmp.map((b) => (
                        <li key={b.employee_id} className="flex flex-wrap items-center gap-x-2 gap-y-1">
                          <Avatar name={b.employee_name} personId={b.employee_id} size={22} /><span>{b.employee_name}</span>
                          <span className="tabular-nums text-ink-secondary">{minutesText(b.total_seconds)}{b.running ? ", running" : ""}</span>
                          {b.running && !viewOnly && <button type="button" onClick={() => void stopTimer((labor?.entries || []).filter((e) => e.running && e.employee_id === b.employee_id).map((e) => e.id), "Timer stopped")} aria-label={`Stop ${b.employee_name}'s timer`} className="hit44 rounded text-label font-medium text-rose-700 hover:underline">Stop</button>}
                        </li>
                      ))}
                    </ul>
                  ) : <span className="text-ink-tertiary">No time logged yet</span>}
                </Value>
                {!viewOnly && can("can_assign_staff") && !d.assigned_to?.id && <SuggestedTechs orderId={d.id} emps={emps} onPick={(id) => reassign("assigned_to_id", id)} />}
              </div>
              <JobCardFields sheet orderId={order.id} typeId={(d as any).type_id} value={(d as any).custom_data} onFlash={flash} readOnly={viewOnly}
                hasCode={!!dev.has_passcode} passcode={dev.id && (dev.has_passcode || codeFits) ? <DevicePasscode bare assetId={String(dev.id)} hasPasscode={!!dev.has_passcode} readOnly={viewOnly} onFlash={flash} onChanged={passcodeChanged} /> : undefined}
                onSaved={(cd) => setD({ ...d, custom_data: cd } as Detail)} onStale={() => void reload()} />
            </SheetSection>

            <SheetSection title="Notes">
              <NotesEditor readOnly={viewOnly} initTech={d.tech_notes || ""} initConcl={d.conclusion || ""} onSave={saveNotes} draft={drafts.bench} onPending={(f) => setPending("notes", f)}
                teamNotes={<TeamNotes sheet draft={drafts.team} orderId={order.id} readOnly={viewOnly} onChanged={bump} />} />
            </SheetSection>

            <div className="mt-7">
              <ChecklistLine lists={checks} canAdd={!viewOnly && !checklistLock && can("can_create_checklist")} onOpen={() => setTab("checklists")} />
              <JobTasks orderId={order.id} emps={emps} readOnly={viewOnly} onFlash={flash} />
              <IntakePhotos itemWord={itemWord} readOnly={viewOnly} orderId={order.id} photos={d.intake_photos} onChanged={reload} onFlash={flash} />
              {d.signature && (
                <SheetLine title="Customer signature" action={!viewOnly && <ControlButton className={TOUCH} onClick={() => setSigOpen(true)}>Sign again</ControlButton>}
                  note={<img src={d.signature} alt="Customer signature" style={{ background: "#fff" }} className="h-14 max-w-[220px] rounded border border-hairline object-contain" />} />
              )}
              <SheetLine title="Bench ticket" note="Scan it with a barcode gun to open this job."
                action={<ControlButton className={TOUCH} icon={<M n="print" c="text-base text-ink-tertiary" />} onClick={printWO}>Print sticker</ControlButton>} />
            </div>
          </>)}

          {shown === "services" && (
            <>
              <ServicesTab orderId={order.id} locationId={(d as any).location_id} deviceId={d.device?.id} lines={d.lines} total={d.total} tax={d.tax} onFlash={flash} onChanged={reload}
                isEstimate={isEst} emps={emps} locked={!!linesLock} closed={isClosed} lockNote={linesLock} recsLocked={closedToMe || statusLock}
                clockFor={isEst ? undefined : lineClock} canBuy={canBuy} onOpenParts={() => setPartsOpen(true)} />
              {(d as any).profit_line && <div className="mt-7"><ProfitLine data={(d as any).profit_line} /></div>}
            </>
          )}
          {shown === "checklists" && <ChecklistsTab key={order.id} orderId={order.id} typeId={(d as any).type_id} deviceId={d.device?.id} status={d.status} viewOnly={viewOnly} lock={checklistLock}
            holds={statuses.length && !isClosed && !closedForEdit ? (isEst ? "estimate" : "job") : undefined} drafts={drafts.checks} onPending={setPending} onChanged={checklistsChanged} />}
          {shown === "invoices" && can("can_view_invoices_tab") && <BillingTab takesAdvance={!isEst && !isClosed} isEstimate={isEst} askPay={askPay} onAsked={() => setAskPay(false)} onChanged={reload}
            orderId={order.id} customer={c.name} lines={d.lines} total={d.total} paid={d.job_paid} writtenOff={(d as any).written_off || 0} nothingDone={!!(d as any).nothing_done}
            deposit={(d as any).deposit_amount} currencyCode={(d as any).currency_code} fxRate={(d as any).fx_rate} currencySymbol={(d as any).currency_symbol}
            onCurrencyChange={(code, rate, symbol) => setD({ ...d, currency_code: code, fx_rate: rate, currency_symbol: symbol } as any)} onFlash={flash} />}
          {shown === "activity" && <ActivityPanel orderId={order.id} layout="tab" draft={drafts.activity} know={know} refreshKey={activityKey} onChanged={() => { void fetchJob(); }} />}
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
export function DevicePasscode({ assetId, hasPasscode, onFlash, onChanged, readOnly = false, bare = false, noun = "device" }: {
  noun?: string;      // what the code opens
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
          <input type="password" autoComplete="off" autoFocus value={val} onChange={(e) => setVal(e.target.value)} aria-label={`${noun[0].toUpperCase()}${noun.slice(1).toLowerCase()} passcode`}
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
        <button type="button" onClick={() => setEditing(true)} className="hit44 flex items-center gap-1.5 rounded font-medium text-ink-secondary hover:text-primary"><M n="lock" c="text-sm text-ink-tertiary" />Add {noun.toLowerCase()} passcode</button>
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
type JobLink = { id: string; order_number: string };
const OUTCOMES: [string, string][] = [["open", "Open"], ["fixed", "Fixed"], ["cant_fix", "Can't fix"], ["declined", "Declined"]];
const OUT_TONE: Record<string, string> = { fixed: "bg-emerald-50 text-emerald-700 ring-emerald-200", cant_fix: "bg-amber-50 text-amber-700 ring-amber-200", declined: "bg-slate-100 text-ink-secondary ring-slate-200", open: "bg-white text-ink-primary ring-slate-300" };

// Settings › Industry & assets › "Several items per job". Hidden unless the shop has it on, except a
// job that already holds several items still lists them (read-only) after it's switched off.
function JobItems({ kept, onPending, orderId, client, onFlash, onChanged, readOnly = false }: { kept: AddDraft; onPending: (save: (() => Promise<boolean>) | null) => void; orderId: string; client: { id: string; name?: string } | null; onFlash: (m: string) => void; onChanged?: () => void; readOnly?: boolean }) {
  const { can } = useMe();
  const term = useTerminology();
  const nav = useNavigate();
  const [st, setSt] = useState<{ enabled: boolean; items: JobItem[]; split_from?: JobLink | null; split_off?: JobLink[]; job_unbilled?: number } | null>(null);
  // "Collect & invoice": pick what the customer is taking now (null = not picking).
  const [pick, setPick] = useState<Set<string> | null>(null);
  const [jobLines, setJobLines] = useState<boolean | null>(null);
  const [busy, setBusy] = useState(false);
  const [adding, setAdding] = useState(!!kept.typed);
  const [labels, setLabels] = useState(false);
  const load = () => api.get<any>(`/orders/${orderId}/items`).then((r) => setSt({ enabled: !!r.enabled, items: r.items || [], split_from: r.split_from, split_off: r.split_off || [], job_unbilled: r.job_unbilled || 0 })).catch(() => setSt(null));
  useEffect(() => { load(); setPick(null); /* eslint-disable-next-line */ }, [orderId]);
  if (!st || (!st.enabled && st.items.length < 2)) return null;
  const ro = !st.enabled || readOnly;
  async function call(fn: () => Promise<any>, ok?: string) {
    try { const r = await fn(); if (r?.items) setSt((s) => (s ? { ...s, items: r.items } : s)); if (ok) onFlash(ok); onChanged?.(); }
    catch (e: any) { onFlash(e?.message || "Couldn't save that"); }
  }
  /** Returns what went wrong, or null. */
  async function add(body: Record<string, unknown>): Promise<string | null> {
    // Sent again after a lost answer, the same item goes under the same key, so it is added once.
    const text = JSON.stringify(body);
    if (kept.body !== text) { kept.body = text; kept.key = idempotencyKey(); }
    try {
      const r = await api.postOnce<any>(`/orders/${orderId}/items`, body, kept.key);
      kept.body = "";
      setSt((s) => (s ? { ...s, items: r.items || s.items } : s)); onFlash("Item added"); onChanged?.();
      return null;
    } catch (e: any) { if (e?.status === 409) void load(); return refusalOf(e).message || "Couldn't add that item"; }
  }
  const seesItems = can("can_view_asset_info") || can("can_create_tickets");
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
      actions={!adding && !pick && (!ro || seesItems) ? (<>
        {canBill && <button onClick={startPick} className={btnSecondary}><M n="shopping_bag" c="text-sm" />Collect &amp; invoice</button>}
        {!ro && can("can_create_tickets") && <button onClick={() => setAdding(true)} className={btnSecondary}><M n="add" c="text-sm" />Add item</button>}
        {seesItems && <button onClick={() => setLabels(true)} className={btnSecondary}><M n="print" c="text-sm" />Print labels</button>}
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
      {adding && <AddItem client={client} kept={kept} onPending={onPending} onAdd={add} onClose={() => { kept.typed = kept.err = null; onPending(null); setAdding(false); }} />}
      {labels && <PrintLabels orderId={orderId} canNumber={!ro && can("can_create_tickets")} onClose={() => setLabels(false)} onNumbered={load} />}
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
                  {it.asset?.serial && <span className="text-xs text-ink-tertiary">{numberWord(it.asset, term)} <span className="font-mono">{it.asset.serial}</span></span>}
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

/* ---- Intake condition photos — how the device looked at check-in (dispute protection) ---- */
type IntakePhoto = { id: string; url: string; marked_id?: string; marked_url?: string };
function IntakePhotos({ orderId, photos, onChanged, onFlash, readOnly = false, itemWord }: {
  itemWord: string;      // what the photos show
  orderId: string; photos?: IntakePhoto[]; onChanged: () => void; onFlash: (m: string) => void; readOnly?: boolean;
}) {
  const assets = useAssets();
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
      note={list.length ? assets ? `How the ${itemWord} looked at check-in.` : "Taken at check-in." : readOnly ? "No photos." : assets ? `No photos yet. Snap how the ${itemWord} arrived to protect against disputes.` : "No photos yet."}>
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
