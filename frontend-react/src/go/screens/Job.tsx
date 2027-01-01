// One job: who, what device, what's wrong; photos, items and the customer's signature; and one main
// button that does the next step (Mark ready → Finish & take payment). Ordinary status changes show
// at once and roll back if refused (409 gates in plain words), and are queued offline. Finishing and
// payment are online only: pay first, then close, so a job is never closed on a payment that failed.
import { NO_CUSTOMER } from "../../lib/noCustomer";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { AlertTriangle, Camera, Check, ChevronDown, ChevronLeft, CloudOff, Ellipsis, ExternalLink, ListTodo, Loader2, MessageCircle, Minus, Pause, PenLine, Phone, Plus, RefreshCw, PackageSearch, Smartphone, Tag, Timer, Trash2, User, Wrench, X } from "lucide-react";
import { api } from "../../api/client";
import { useMe } from "../../context/Me";
import AuthedImage from "../../components/AuthedImage";
import { Card, Empty, GoButton, IconButton, Page, PrimaryButton, Sheet, SkeletonRows, StatusBadge, StatusDot, goButtonClass, humanKey } from "../components/ui";
import ItemsSheet from "../components/ItemsSheet";
import SignatureSheet from "../components/SignatureSheet";
import PaySheet from "../components/PaySheet";
import { useLock } from "../components/Lock";
import TaskSheet from "../components/TaskSheet";
import MessageSheet from "../components/MessageSheet";
import { PHOTO_LABELS, addPhotosToJob, labelName, setPhotoLabel, shrinkPhoto, uploadPhoto, type IntakePhoto, type PhotoLabel } from "../lib/photos";
import NotesCard from "../components/NotesCard";
import ChecklistCard from "../components/ChecklistCard";
import PartRequestSheet from "../components/PartRequestSheet";
import { useJobTimer } from "../lib/useJobTimer";
import { checkFinish } from "../lib/finish";
import { finishTarget, money } from "../lib/pay";
import { NO_CUSTOMER_UNPAID, refusal } from "../lib/statusChange";
import CustomerBox from "../../components/CustomerBox";
import { confirmDialog } from "../../lib/dialog";
import { contactsServer } from "../../components/customerBox/server";
import { jobCustomer } from "../../pages/orders/jobCustomer";
import { goQueue } from "../lib/offlineQueue";
import { changeStatus } from "../lib/statusChange";
import { haptic } from "../lib/scanner";
import { announceChange, useQueueStatus, useStatuses, useToast, useWide, type StatusMeta } from "../lib/useGo";
import { hm, utc } from "../lib/time";
import { nextStep } from "../../lib/nextStatus";
import { rowDetail, rowWhen } from "../lib/rows";

type Order = {
  id: string; order_number: string; status: string; is_estimate?: boolean; complaint?: string | null; diagnosis?: string | null;
  total?: number; scheduled_for?: string | null; due_at?: string | null; overdue_by_date?: boolean; status_entered_at?: string | null;
  client?: { id: string; name: string; phone?: string | null; watch_out?: string | null } | null;
  device?: { id: string; brand?: string | null; model?: string | null; serial?: string | null; imei?: string | null; vin?: string | null; watch_out?: string | null } | null;
  assigned_to?: { id: string; name: string } | null;
  lines?: { id: string; description?: string; qty?: number; total?: number; unit_price?: number; line_type?: string; kind?: string }[];
  status_logs?: { from?: string; to: string; at: string; note?: string | null }[];
  intake_photos?: IntakePhoto[];
  signed?: boolean;
  client_msg_unread?: number;
  tech_notes?: string | null; conclusion?: string | null; priority?: number; created_at?: string | null;
};
type Line = NonNullable<Order["lines"]>[number];

const GROUP_ORDER = ["new", "in_progress", "pending", "ready", "closed", "dropped"];
const GROUP_LABEL: Record<string, string> = { new: "New", in_progress: "In progress", pending: "Waiting", ready: "Ready", closed: "Done", dropped: "Cancelled" };
// "Ready" → "ready" for the main button ("Mark ready"); leaves names that start with an acronym ("QC check") alone.
const sentenceCase = (name: string) => /^[A-Z][^A-Z]/.test(name) ? name[0].toLowerCase() + name.slice(1) : name;
const when = (iso?: string | null) => iso ? new Date(iso).toLocaleString([], { weekday: "short", day: "numeric", month: "short", hour: "numeric", minute: "2-digit" }) : "";

function Detail({ icon, label, children }: { icon: React.ReactNode; label: string; children: React.ReactNode }) {
  return (
    <div className="flex gap-3 py-3 first:pt-0 last:pb-0">
      <span className="mt-0.5 text-ink-tertiary">{icon}</span>
      <div className="min-w-0 flex-1">
        <p className="text-go-sub text-ink-tertiary">{label}</p>
        <div className="text-go-body text-ink-primary break-words">{children}</div>
      </div>
    </div>
  );
}

export default function Job() {
  const { id = "" } = useParams();
  const nav = useNavigate();
  const wide = useWide();
  const toast = useToast();
  const { confirmMoney } = useLock();
  const { me, can } = useMe();
  const fmt = (n?: number | null) => money(me?.currency, n);
  const [order, setOrder] = useState<Order | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [allowed, setAllowed] = useState<string[] | null>(null);
  const [sheet, setSheet] = useState(false);
  const [pending, setPending] = useState(false);   // a change is on screen but not confirmed yet
  const [open, setOpen] = useState<null | "items" | "sign" | "pay" | "task" | "more" | "line" | "photo" | "msg" | "shoot">(null);
  const shootLabel = useRef<PhotoLabel | null>(null);
  const [partName, setPartName] = useState<string | null>(null);   // the "ask for a part" sheet
  const [line, setLine] = useState<Line | null>(null);
  const [photo, setPhoto] = useState<IntakePhoto | null>(null);
  const [uploading, setUploading] = useState(0);
  const [balance, setBalance] = useState<number | null>(null);
  const [finishing, setFinishing] = useState(false);
  // The customer sheet, and the server's sentence when a status change sent the user there.
  const [customerOpen, setCustomerOpen] = useState<null | { why?: string }>(null);
  const customerTyped = useRef(false);      // someone new is half typed in there
  const closeCustomer = async () => {
    if (customerTyped.current && !(await confirmDialog("What you typed will be lost.", { title: "Leave without adding the customer?", confirmLabel: "Discard", cancelLabel: "Keep editing", danger: true }))) return;
    customerTyped.current = false; setCustomerOpen(null);
  };
  const customerJob = useMemo(() => jobCustomer(id), [id]);
  const mayEdit = !!me && can("can_edit_tickets");
  /** A refused status change: unpaid with no customer opens the customer sheet (for those who may add one). */
  function showRefusal(r: { title: string; message: string; code?: string }) {
    if (r.code === NO_CUSTOMER_UNPAID && mayEdit) { setCustomerOpen({ why: r.message }); return; }
    toast({ title: r.title, body: r.message, tone: "error" });
  }
  const finishAfterPay = useRef(false);
  const fileRef = useRef<HTMLInputElement>(null);
  const mayClose = !!me && can("can_close_tickets");
  const mayPay = !!me && can("can_take_payments");
  const { list, byKey } = useStatuses(order?.is_estimate ? "estimate" : "work_order");
  const timer = useJobTimer(id, me?.clock_wo_enabled !== false);

  const load = useCallback(async () => {
    setErr(null);
    try {
      const o = await api.get<Order>(`/orders/${encodeURIComponent(id)}`);
      setOrder(o);
      api.get<{ items: string[] }>(`/statuses/allowed/${encodeURIComponent(id)}`).then((r) => setAllowed(r.items || [])).catch(() => setAllowed(null));
      api.get<{ remaining: number }>(`/cash/orders/${encodeURIComponent(id)}/payment-context`).then((r) => setBalance(r.remaining)).catch(() => setBalance(null));
    } catch (e: any) {
      setErr(e?.status === 404 ? "This job doesn't exist in your shop." : e?.status === 403 ? (e.message || "You can't open this job.") : navigator.onLine ? (e?.message || "Couldn't load the job") : "You're offline and this job isn't saved on the phone yet.");
    }
  }, [id]);
  useEffect(() => { setOrder(null); setAllowed(null); setPending(false); load(); }, [load]);

  // A queued change went through once the queue drains: drop the "not sent" mark and show the server's view.
  const q = useQueueStatus();
  useEffect(() => {
    if (pending && q.pending === 0 && q.online && !q.syncing) { setPending(false); load(); }
  }, [q.pending, q.online, q.syncing]);

  const choices = useMemo(() => {
    const ordered = [...list].sort((a, b) => (a.sort_order ?? 0) - (b.sort_order ?? 0));
    const ok = allowed ? new Set(allowed) : null;
    const pick = ordered.filter((s) => !ok || ok.has(s.key));
    const next = nextStep(ordered, order?.status, allowed);
    // a "waiting for parts" status this job may move to (prefer one that says "part")
    const waiting = pick.filter((s) => s.status_group === "pending" && s.key !== order?.status);
    const waitingParts = waiting.find((s) => /part/i.test(s.name)) || null;
    return { pick, next, waitingParts };
  }, [list, allowed, order?.status]);

  async function pickStatus(s: StatusMeta) {
    if (!order || s.key === order.status) { setSheet(false); return; }
    setSheet(false);
    const from = order.status;
    setPending(true);
    const r = await changeStatus({
      orderId: order.id, from, to: s.key, toName: s.name,
      apply: (key) => setOrder((o) => (o ? { ...o, status: key } : o)),
      mutate: (m, u, b) => goQueue().mutate(m, u, b),
    });
    if (r.kind === "saved") {
      setPending(false);
      haptic();
      if (r.data?.converted_order_id) { toast({ title: "Converted to a work order" }); nav(`/job/${encodeURIComponent(r.data.converted_order_id)}`, { replace: true }); return; }
      toast({ title: `Moved to ${s.name}`, body: r.data?.triggers_payment ? "Take the payment in Teckli on the counter." : undefined });
      load();
    } else if (r.kind === "queued") {
      toast(r.held
        ? { title: "Saved on this phone", body: "This shop only accepts changes from its own network. It will send when you're back on shop Wi-Fi.", tone: "warn" }
        : { title: "Saved on this phone", body: "You're offline. It will send when you're back online.", tone: "warn" });
    } else {
      setPending(false);
      showRefusal(r);
    }
  }

  async function onPhotos(files: FileList | null) {
    if (!order || !files?.length) return;
    if (!navigator.onLine) { toast({ title: "You're offline", body: "Photos need a connection to upload.", tone: "warn" }); return; }
    const list = Array.from(files).slice(0, 10);
    setUploading(list.length);
    const ids: string[] = [];
    let why: string | undefined;   // e.g. the 10 MB limit, so a skipped photo isn't a mystery
    for (const f of list) {
      try { ids.push(await uploadPhoto(await shrinkPhoto(f))); } catch (e: any) { why = e?.message; }
      setUploading((n) => Math.max(0, n - 1));
    }
    if (fileRef.current) fileRef.current.value = "";
    if (!ids.length) { toast({ title: "Photos didn't upload", body: why, tone: "error" }); return; }
    if (why) toast({ title: `${list.length - ids.length} photo${list.length - ids.length === 1 ? "" : "s"} skipped`, body: why, tone: "warn" });
    try {
      const photos = await addPhotosToJob(order.id, ids, shootLabel.current);
      setOrder((o) => (o ? { ...o, intake_photos: photos } : o));
      haptic();
    } catch (e: any) { toast({ title: "Couldn't add the photos", body: e?.message, tone: "error" }); }
  }

  // Pick what the photo shows, then open the camera (the tap on the label is the user gesture iOS needs).
  function shoot(label: PhotoLabel | null) {
    shootLabel.current = label;
    setOpen(null);
    fileRef.current?.click();
  }
  async function relabel(p: IntakePhoto, label: PhotoLabel | null) {
    if (!order) return;
    if (!navigator.onLine) { toast({ title: "You're offline", body: "Labels need a connection.", tone: "warn" }); return; }
    try {
      const photos = await setPhotoLabel(order.id, p.id, label);
      setOrder((o) => (o ? { ...o, intake_photos: photos } : o));
      setPhoto({ ...p, label });
      haptic();
    } catch (e: any) { toast({ title: "Couldn't label the photo", body: e?.message, tone: "error" }); }
  }

  async function setLineQty(l: Line, qty: number) {
    if (!order) return;
    try {
      if (qty <= 0) await api.del(`/orders/${encodeURIComponent(order.id)}/lines/${encodeURIComponent(l.id)}`);
      else await api.patch(`/orders/${encodeURIComponent(order.id)}/lines/${encodeURIComponent(l.id)}`, { qty });
      setOpen(null);
      load();
    } catch (e: any) { toast({ title: "Couldn't change the item", body: e?.message, tone: "error" }); }
  }

  // Finish: check the close first, then either close, or take the payment and close in one step.
  const target = useMemo(() => finishTarget(list, allowed), [list, allowed]);
  const [finishPay, setFinishPay] = useState(false);
  function finished() {
    if (!order || !target) return;
    haptic();
    toast({ title: `${order.order_number} finished`, body: target.name });
    announceChange("jobs");
    timer.reload();   // the server stops any timer still running on the job
    load();
  }
  async function closeJob() {
    if (!order || !target) return;
    if (!navigator.onLine) { toast({ title: "You're offline", body: "Finishing a job needs a connection.", tone: "warn" }); return; }
    setFinishing(true);
    try {
      await api.patch(`/orders/${encodeURIComponent(order.id)}/status`, { status: target.key });
      finished();
    } catch (e: any) {
      let data: any = null; try { data = JSON.parse(e?.body || "null"); } catch { /* not JSON */ }
      showRefusal(refusal(e?.status ?? 0, data, target.name));
    } finally { setFinishing(false); }
  }
  // Money on a phone that's been idle asks for the PIN before the payment sheet opens.
  async function openPay(thenFinish: boolean) {
    setOpen(null);
    if (!(await confirmMoney(thenFinish ? "Finish and take payment" : "Take a payment"))) return;
    finishAfterPay.current = thenFinish;
    setFinishPay(thenFinish);
    setOpen("pay");
  }
  async function finish() {
    if (!order || !target) return;
    if (!navigator.onLine) { toast({ title: "You're offline", body: "Finishing a job needs a connection.", tone: "warn" }); return; }
    const paying = mayPay && (balance ?? 0) > 0.009;
    // Ask before any money moves: a job that can't close must not take the customer's cash.
    setFinishing(true);
    let ok: Awaited<ReturnType<typeof checkFinish>>;
    try { ok = await checkFinish(api.post, order.id, target.key, target.name, paying); }
    catch (e: any) { toast({ title: "Couldn't finish the job", body: e?.message, tone: "error" }); return; }
    finally { setFinishing(false); }
    if (!ok.ok) { showRefusal(ok); return; }
    if (paying) { openPay(true); return; }
    closeJob();
  }

  const back = !wide && (
    <button onClick={() => (history.length > 1 ? nav(-1) : nav("/today"))} aria-label="Back"
      className="-ml-2 h-11 min-w-[2.75rem] pr-2 inline-flex items-center text-primary font-medium">
      <ChevronLeft size={26} />Back
    </button>
  );
  const headerRight = (
    <div className="flex -mr-2">
      <IconButton label="Refresh" onClick={load} icon={<RefreshCw size={20} />} />
      <IconButton label="More actions" onClick={() => setOpen("more")} icon={<Ellipsis size={22} />} />
    </div>
  );

  if (err) return <Page title="Job" back={back}><Empty icon={<AlertTriangle size={22} />} title="Can't open this job" body={err} action={<Link to="/today" className={goButtonClass("link")}>Back to Today</Link>} /></Page>;
  if (!order) return <Page title="Job" back={back}><SkeletonRows n={2} /></Page>;

  const meta = byKey.get(order.status);
  const group = meta?.status_group || "new";
  const isClosed = group === "closed" || group === "dropped";
  const device = order.device ? [order.device.brand, order.device.model].filter(Boolean).join(" ") || "Device" : "";
  const ident = order.device ? (order.device.imei ? `IMEI ${order.device.imei}` : order.device.serial ? `Serial ${order.device.serial}` : order.device.vin ? `VIN ${order.device.vin}` : "") : "";
  const watch = [order.client?.watch_out, order.device?.watch_out].filter(Boolean).join(" · ");
  const lines = order.lines || [];
  const photos = order.intake_photos || [];
  const roleAddsItems = can("can_add_services") || can("can_add_products");
  const mayAddItems = !isClosed && roleAddsItems;
  const owes = (balance ?? 0) > 0.009;

  // The main button: the next step for where this job is.
  let primary: { label: string; run: () => void; note?: string };
  if (isClosed) {
    primary = mayPay && owes ? { label: `Take payment · ${fmt(balance)}`, run: () => openPay(false) }
      : { label: "Change status", run: () => setSheet(true) };
  } else if (group === "ready" && !order.is_estimate) {
    primary = !target || !mayClose ? { label: "Change status", run: () => setSheet(true), note: mayClose ? undefined : "Ready. Front desk finishes the job and takes payment." }
      : { label: mayPay && owes ? `Finish & take ${fmt(balance)}` : "Finish job", run: finish };
  } else if (choices.next) {
    primary = { label: `Mark ${sentenceCase(choices.next.name)}`, run: () => pickStatus(choices.next!) };
  } else {
    primary = { label: "Change status", run: () => setSheet(true) };
  }

  const due = rowWhen({ due_at: order.due_at, overdue: order.overdue_by_date });
  const booked = utc(order.created_at)?.toLocaleDateString([], { weekday: "short", day: "numeric", month: "short" });
  const action = "min-h-[4rem] rounded-xl border-[0.5px] border-slate-200 bg-white flex flex-col items-center justify-center gap-1 text-go-caption font-semibold text-ink-primary active:bg-slate-50 disabled:opacity-40";

  return (
    <>
      <Page title={order.client?.name || NO_CUSTOMER} back={back} right={headerRight}
        caption={<><span className="font-mono">{order.order_number}</span>{booked ? ` · Booked ${booked}` : ""}</>}
        subtitle={<>
          {rowDetail({ device, complaint: order.complaint }) && <p className="truncate">{rowDetail({ device, complaint: order.complaint })}</p>}
          <div className="mt-2 flex flex-wrap items-center gap-x-3">
            <button onClick={() => setSheet(true)} className="inline-flex items-center gap-1.5 min-h-[2.75rem] -my-1.5"><StatusBadge meta={meta} statusKey={order.status} pending={pending} /><ChevronDown size={16} className="text-ink-tertiary" /></button>
            {due && <span className={`text-go-sub tabular-nums ${due.late ? "font-semibold text-rose-700" : "text-ink-secondary"}`}>{due.late ? due.text : `Due ${due.text}`}</span>}
            {pending && <span className="inline-flex items-center gap-1 text-go-sub text-amber-700"><CloudOff size={14} />Not sent yet</span>}
            {order.is_estimate && <span className="text-go-sub text-ink-tertiary">Estimate</span>}
          </div>
        </>}
        footer={<>
          {primary.note && <p className="mb-2 text-center text-go-sub text-ink-secondary">{primary.note}</p>}
          <div className="flex gap-2">
            <PrimaryButton onClick={primary.run} disabled={finishing} className="flex-1">{finishing ? "Finishing…" : primary.label}</PrimaryButton>
            {primary.label !== "Change status" && (
              <GoButton main onClick={() => setSheet(true)} aria-label="Other statuses" className="w-14 shrink-0 !px-0"><ChevronDown size={22} /></GoButton>
            )}
          </div>
        </>}>
        {watch && (
          <div className="mb-3 flex gap-2 rounded-xl border-[0.5px] border-amber-200 bg-amber-50 p-3 text-go-body text-amber-800">
            <AlertTriangle size={18} className="mt-0.5 shrink-0" /><span>{watch}</span>
          </div>
        )}
        <Card className="p-4">
          <Detail icon={<User size={18} />} label="Customer">
            {order.client?.name || NO_CUSTOMER}
            {!order.client && mayEdit && !isClosed && (
              <button type="button" onClick={() => setCustomerOpen({})} className="mt-1.5 flex min-h-[2.75rem] items-center gap-1.5 text-go-body font-semibold text-primary">
                <Plus size={18} />Customer
              </button>
            )}
          </Detail>
          {device && <Detail icon={<Smartphone size={18} />} label="Device">{device}{ident && <span className={`block text-go-sub text-ink-secondary ${order.device?.imei ? "font-mono" : ""}`}>{ident}</span>}</Detail>}
          {(order.complaint || order.diagnosis) && (
            <Detail icon={<Wrench size={18} />} label="Problem">
              {order.complaint}
              {order.diagnosis && <span className="block mt-1 text-ink-secondary">Diagnosis: {order.diagnosis}</span>}
            </Detail>
          )}
        </Card>

        <div className={`mt-3 grid ${roleAddsItems ? "grid-cols-5" : "grid-cols-4"} gap-1.5`}>
          {order.client?.phone
            ? <a href={`tel:${order.client.phone.replace(/[^\d+]/g, "")}`} className={action}><Phone size={20} />Call</a>
            : <button disabled className={action}><Phone size={20} />Call</button>}
          <button onClick={() => setOpen("msg")} disabled={!order.client} className={`${action} relative`}>
            <MessageCircle size={20} />Message
            {!!order.client_msg_unread && <span className="absolute right-1.5 top-1.5 min-w-[1.125rem] h-[1.125rem] px-1 rounded-full bg-rose-500 text-white text-go-caption font-semibold leading-[1.125rem] text-center">{order.client_msg_unread}</span>}
          </button>
          <button onClick={() => setOpen("shoot")} disabled={isClosed} className={action}>{uploading ? <Loader2 size={20} className="animate-spin" /> : <Camera size={20} />}Photo</button>
          {roleAddsItems && <button onClick={() => setOpen("items")} disabled={isClosed} className={action}><Plus size={20} />Item</button>}
          {timer.onThis
            ? <button onClick={timer.pause} disabled={timer.busy} className={`${action} !border-blue-200 !bg-blue-50 !text-blue-800`}><Pause size={20} />Pause</button>
            : <button onClick={() => timer.start(order.order_number)} disabled={me?.clock_wo_enabled === false || isClosed || timer.busy} className={action}><Timer size={20} />Start</button>}
        </div>
        <input ref={fileRef} type="file" accept="image/*" capture="environment" multiple hidden onChange={(e) => onPhotos(e.target.files)} />
        {me?.clock_wo_enabled !== false && (timer.onThis || timer.totalSec > 0 || timer.otherJob) && (
          <div className={`mt-3 flex items-center gap-3 rounded-xl border-[0.5px] px-4 py-3 ${timer.onThis ? "border-blue-200 bg-blue-50" : "border-slate-200 bg-white"}`} role="status">
            <Timer size={18} className={timer.onThis ? "text-blue-700" : "text-ink-tertiary"} />
            <div className="min-w-0 flex-1 text-go-body">
              {timer.onThis
                ? <><span className="font-semibold text-blue-900">Timer running</span> <span className="tabular-nums text-blue-900">{hm(timer.runningSec)}</span>{timer.sharing && <span className="block text-go-sub text-blue-900/80">Split with your other running job</span>}</>
                : timer.otherJob ? <span className="text-ink-secondary">Your timer is on {timer.otherJob}</span>
                : <span className="text-ink-secondary">Not running</span>}
              {timer.totalSec > 0 && <span className="block text-go-sub text-ink-secondary">Worked on this job: <span className="tabular-nums">{hm(timer.totalSec)}</span></span>}
            </div>
          </div>
        )}

        {(photos.length > 0 || uploading > 0) && (
          <div className="mt-4">
            <h2 className="px-4 mb-1.5 text-go-sub font-medium text-ink-tertiary">Photos <span className="tabular-nums">{photos.length}</span></h2>
            <div className="flex gap-2 overflow-x-auto pb-1">
              {photos.map((p) => (
                <button key={p.id} onClick={() => { setPhoto(p); setOpen("photo"); }} className="relative h-20 w-20 shrink-0 overflow-hidden rounded-xl" aria-label={p.label ? `Open ${labelName(p.label)} photo` : "Open photo"}>
                  <AuthedImage src={p.marked_url || p.url} alt={p.label ? `${labelName(p.label)} photo` : "Job photo"} className="h-20 w-20 object-cover" />
                  {p.label && <span className={`absolute left-1 bottom-1 rounded-md px-1.5 py-0.5 text-go-caption font-semibold text-white ${p.label === "damage" ? "bg-rose-600" : p.label === "after" ? "bg-emerald-700" : "bg-ink-primary/80"}`}>{labelName(p.label)}</span>}
                </button>
              ))}
              {Array.from({ length: uploading }).map((_, i) => <div key={`u${i}`} className="sk h-20 w-20 shrink-0 rounded-xl" />)}
            </div>
          </div>
        )}

        <div className="mt-4">
          <h2 className="px-4 mb-1.5 text-go-sub font-medium text-ink-tertiary">Items</h2>
          <Card className="p-4 divide-y-[0.5px] divide-slate-200">
            {order.assigned_to && <div className="flex justify-between py-2.5 first:pt-0"><span className="text-ink-secondary">Technician</span><span className="font-medium text-ink-primary">{order.assigned_to.name}</span></div>}
            {order.scheduled_for && <div className="flex justify-between py-2.5 first:pt-0"><span className="text-ink-secondary">Scheduled</span><span className="font-medium text-ink-primary">{when(order.scheduled_for)}</span></div>}
            {order.due_at && <div className="flex justify-between py-2.5 first:pt-0"><span className="text-ink-secondary">Due</span><span className={`font-medium ${order.overdue_by_date ? "text-rose-700" : "text-ink-primary"}`}>{when(order.due_at)}{order.overdue_by_date ? " · overdue" : ""}</span></div>}
            {lines.map((l) => (
              <button key={l.id} onClick={() => { if (!isClosed) { setLine(l); setOpen("line"); } }} className="w-full flex justify-between gap-3 py-2.5 first:pt-0 text-left">
                <span className="text-ink-primary min-w-0 truncate">{(l.qty ?? 1) !== 1 ? `${l.qty} × ` : ""}{l.description || humanKey(l.line_type || "item")}</span>
                <span className="tabular-nums text-ink-secondary">{fmt(l.total)}</span>
              </button>
            ))}
            {mayAddItems && (
              <button onClick={() => setOpen("items")} className="w-full min-h-[2.75rem] flex items-center gap-2 py-2.5 first:pt-0 font-semibold text-primary">
                <Plus size={18} />Add service or part
              </button>
            )}
            <div className="flex justify-between pt-2.5 first:pt-0"><span className="font-semibold text-ink-primary">Total</span><span className="font-semibold tabular-nums text-ink-primary">{fmt(order.total)}</span></div>
            {balance != null && (order.total ?? 0) > 0 && (
              <div className="flex justify-between pt-1.5 text-go-body"><span className="text-ink-secondary">{owes ? "Still to pay" : "Paid"}</span><span className={`tabular-nums font-medium ${owes ? "text-ink-primary" : "text-emerald-700"}`}>{owes ? fmt(balance) : "In full"}</span></div>
            )}
          </Card>
        </div>

        <ChecklistCard orderId={order.id} readOnly={isClosed} />
        <NotesCard orderId={order.id} techNotes={order.tech_notes} conclusion={order.conclusion} readOnly={isClosed}
          onSaved={(n) => setOrder((o) => (o ? { ...o, ...n } : o))} />

        <button onClick={() => setOpen("sign")} className="mt-3 w-full min-h-[3.25rem] rounded-xl border-[0.5px] border-slate-200 bg-white px-4 flex items-center gap-3 text-left active:bg-slate-50">
          <PenLine size={20} className={order.signed ? "text-emerald-600" : "text-ink-tertiary"} />
          <span className="flex-1 font-medium text-ink-primary">{order.signed ? "Customer signed" : "Customer signature"}</span>
          <span className={`text-go-sub font-semibold ${order.signed ? "text-emerald-700" : "text-primary"}`}>{order.signed ? "Sign again" : "Sign now"}</span>
        </button>

        {!!order.status_logs?.length && (
          <div className="mt-5">
            <h2 className="px-4 mb-1.5 text-go-sub font-medium text-ink-tertiary">History</h2>
            <Card className="px-4 py-1 divide-y-[0.5px] divide-slate-200">
              {[...order.status_logs].reverse().slice(0, 4).map((s, i) => (
                <div key={i} className="min-h-[2.75rem] flex items-center justify-between gap-3 text-go-sub">
                  <StatusDot meta={byKey.get(s.to)} statusKey={s.to} />
                  <span className="text-ink-tertiary tabular-nums">{utc(s.at)?.toLocaleString([], { weekday: "short", day: "numeric", month: "short", hour: "numeric", minute: "2-digit" })}</span>
                </div>
              ))}
            </Card>
          </div>
        )}

      </Page>

      <ItemsSheet open={open === "items"} onClose={() => { setOpen(null); load(); }} orderId={order.id} deviceId={order.device?.id} onAdded={() => {}}
        onRequestPart={isClosed ? undefined : (name) => { setOpen(null); load(); setPartName(name); }} />
      <PartRequestSheet open={partName !== null} onClose={() => setPartName(null)} orderId={order.id} initialName={partName || ""}
        waitingStatus={choices.waitingParts} onWaiting={() => choices.waitingParts && pickStatus(choices.waitingParts)} />
      <SignatureSheet open={open === "sign"} onClose={() => setOpen(null)} orderId={order.id} customer={order.client?.name} onSaved={load} />
      <PaySheet open={open === "pay"} onClose={() => setOpen(null)} orderId={order.id} orderNumber={order.order_number} customer={order.client?.name}
        finishTo={finishPay && !isClosed ? target : null} onFinished={() => { finishAfterPay.current = false; setBalance(0); finished(); }}
        onPaid={(left) => { setBalance(left); if (left <= 0.009 && finishAfterPay.current && !isClosed) { finishAfterPay.current = false; closeJob(); } else load(); }} />
      <MessageSheet open={open === "msg"} onClose={() => setOpen(null)} orderId={order.id} customerId={order.client?.id}
        onRead={() => setOrder((o) => (o ? { ...o, client_msg_unread: 0 } : o))} />
      <Sheet open={!!customerOpen} onClose={closeCustomer} title={customerOpen?.why ? "Add a customer first" : "Customer"}>
        <div className="px-2 pb-1">
          {customerOpen?.why && <p className="mb-4 text-go-sub text-amber-800">{customerOpen.why}</p>}
          <CustomerBox touch frame="none" customer={order.client ? { id: order.client.id, name: order.client.name, phone: order.client.phone } : null}
            canEdit={mayEdit} canCreate={can("can_create_clients")} infoHidden={!can("can_view_client_info")} server={contactsServer} job={customerJob} onPending={(f, waits) => { customerTyped.current = !!f || waits; }}
            onChanged={async (c) => { setCustomerOpen(null); haptic(); toast({ title: "Customer added", body: c.name }); announceChange("jobs"); await load(); }}
            onStale={load} />
        </div>
      </Sheet>
      <TaskSheet open={open === "task"} onClose={() => setOpen(null)} orderId={order.id} orderLabel={order.order_number} />

      <Sheet open={open === "shoot"} onClose={() => setOpen(null)} title="What's in the photo?">
        <div className="grid grid-cols-2 gap-2 px-2">
          {PHOTO_LABELS.map((l) => (
            <GoButton key={l.key} onClick={() => shoot(l.key)} className="min-h-[4rem]">
              <Tag size={18} className={l.key === "damage" ? "text-rose-600" : l.key === "after" ? "text-emerald-700" : "text-ink-tertiary"} />{l.name}
            </GoButton>
          ))}
          <GoButton variant="link" main onClick={() => shoot(null)} className="col-span-2"><Camera size={18} />Just a photo</GoButton>
        </div>
      </Sheet>

      <Sheet open={open === "line"} onClose={() => setOpen(null)} title={line?.description || "Item"}>
        {line && (
          <div className="px-2">
            <div className="flex items-center justify-center gap-6 py-4">
              <button onClick={() => setLineQty(line, (line.qty ?? 1) - 1)} aria-label="One less" className="h-14 w-14 rounded-full border border-slate-200 bg-white inline-flex items-center justify-center text-ink-primary"><Minus size={22} /></button>
              <span className="text-go-display font-semibold tabular-nums text-ink-primary">{line.qty ?? 1}</span>
              <button onClick={() => setLineQty(line, (line.qty ?? 1) + 1)} aria-label="One more" className="h-14 w-14 rounded-full border border-slate-200 bg-white inline-flex items-center justify-center text-ink-primary"><Plus size={22} /></button>
            </div>
            <p className="text-center text-ink-secondary">{fmt(line.unit_price)} each</p>
            <GoButton variant="danger" main onClick={() => setLineQty(line, 0)} className="mt-4 w-full"><Trash2 size={18} />Remove from job</GoButton>
          </div>
        )}
      </Sheet>

      <Sheet open={open === "more"} onClose={() => setOpen(null)} title={order.order_number}>
        <div className="space-y-1">
          <button onClick={() => setOpen("task")} className="w-full min-h-[3.25rem] flex items-center gap-3 rounded-xl px-3 text-left text-go-body text-ink-primary active:bg-slate-100"><ListTodo size={20} className="text-ink-tertiary" />Add a task for this job</button>
          {!isClosed && <button onClick={() => { setOpen(null); setPartName(""); }} className="w-full min-h-[3.25rem] flex items-center gap-3 rounded-xl px-3 text-left text-go-body text-ink-primary active:bg-slate-100"><PackageSearch size={20} className="text-ink-tertiary" />Ask for a part to be ordered</button>}
          {mayPay && owes && <button onClick={() => openPay(false)} className="w-full min-h-[3.25rem] flex items-center gap-3 rounded-xl px-3 text-left text-go-body text-ink-primary active:bg-slate-100"><Plus size={20} className="text-ink-tertiary" />Take a payment ({fmt(balance)} owed)</button>}
          <button onClick={() => { setOpen(null); setSheet(true); }} className="w-full min-h-[3.25rem] flex items-center gap-3 rounded-xl px-3 text-left text-go-body text-ink-primary active:bg-slate-100"><Check size={20} className="text-ink-tertiary" />Change status</button>
          <a href={`/orders?open=${encodeURIComponent(order.id)}`} className="w-full min-h-[3.25rem] flex items-center gap-3 rounded-xl px-3 text-go-body text-ink-primary active:bg-slate-100"><ExternalLink size={20} className="text-ink-tertiary" />Open the full job in Teckli</a>
        </div>
      </Sheet>

      {open === "photo" && photo && (
        <div className="fixed inset-0 z-50 bg-black/95 flex items-center justify-center" role="dialog" aria-label="Photo" onClick={() => setOpen(null)}>
          <AuthedImage src={photo.marked_url || photo.url} alt="Job photo" className="max-h-full max-w-full object-contain" />
          {!isClosed && (
            <div className="absolute inset-x-0 bottom-[calc(env(safe-area-inset-bottom)+1rem)] flex justify-center gap-1.5 px-3" onClick={(e) => e.stopPropagation()} role="group" aria-label="What this photo shows">
              {PHOTO_LABELS.map((l) => (
                <button key={l.key} onClick={() => relabel(photo, photo.label === l.key ? null : l.key)} aria-pressed={photo.label === l.key}
                  className={`min-h-[2.75rem] rounded-full px-4 text-go-sub font-semibold ${photo.label === l.key ? "bg-camera-ink text-paper-ink" : "bg-camera-ink/15 text-camera-ink"}`}>{l.name}</button>
              ))}
            </div>
          )}
          <button onClick={() => setOpen(null)} aria-label="Close" className="absolute right-4 top-[calc(env(safe-area-inset-top)+0.75rem)] h-11 w-11 rounded-full bg-white/15 text-white inline-flex items-center justify-center"><X size={22} /></button>
        </div>
      )}

      <Sheet open={sheet} onClose={() => setSheet(false)} title="Change status">
        {!list.length ? <div className="px-2"><SkeletonRows n={2} /></div> : (
          <div className="space-y-0.5">
            {choices.next && (
              <>
                <p className="px-3 pt-1 pb-1 text-go-caption font-semibold text-ink-tertiary">Next step</p>
                <StatusOption s={choices.next} current={false} recommended onPick={pickStatus} />
              </>
            )}
            {GROUP_ORDER.map((g) => {
              const items = choices.pick.filter((s) => (s.status_group || "new") === g && s.key !== choices.next?.key);
              if (!items.length) return null;
              return (
                <div key={g}>
                  <p className="px-3 pt-3 pb-1 text-go-caption font-semibold text-ink-tertiary">{GROUP_LABEL[g]}</p>
                  {items.map((s) => <StatusOption key={s.key} s={s} current={s.key === order.status} onPick={pickStatus} />)}
                </div>
              );
            })}
            {allowed && allowed.length <= 1 && <p className="px-3 py-3 text-go-sub text-ink-secondary">Your role can't move this job from here.</p>}
          </div>
        )}
      </Sheet>
    </>
  );
}

function StatusOption({ s, current, recommended, onPick }: { s: StatusMeta; current: boolean; recommended?: boolean; onPick: (s: StatusMeta) => void }) {
  const color = s.color || "#64748b";
  return (
    <button onClick={() => onPick(s)} aria-current={current ? "true" : undefined}
      className="w-full min-h-[3rem] flex items-center gap-3 rounded-xl px-3 text-left active:bg-slate-100"
      style={recommended ? { background: `${color}1a`, boxShadow: `inset 0 0 0 1px ${color}55` } : undefined}>
      <span className="h-3 w-3 shrink-0 rounded-full" style={{ background: color }} />
      <span className="flex-1 text-go-body font-medium text-ink-primary">{s.name}</span>
      {current && <Check size={20} className="text-primary" aria-label="Current status" />}
    </button>
  );
}
