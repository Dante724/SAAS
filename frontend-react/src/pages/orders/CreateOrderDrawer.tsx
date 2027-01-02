import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { useNavigate } from "react-router-dom";
import TeklySelect from "../../components/TeklySelect";
import ControlButton, { controlClass } from "../../components/ControlButton";
import Drawer from "../../components/Drawer";
import Tabs from "../../components/Tabs";
import { M } from "../../components/Shell";
import DateField from "../../components/DateField";
import CustomerBox, { type CustomerBoxHandle, type Draft } from "../../components/CustomerBox";
import { contactBody, contactsServer, maybeSaved, refusalOf, type Customer } from "../../components/customerBox/server";
import { api, idempotencyKey } from "../../api/client";
import { autoPrintForJob } from "../../lib/autoPrint";
import AutoPrintPicker from "../../components/AutoPrintPicker";
import { dataUrlMime, fileForUpload } from "../../lib/media";
import { alertDialog, confirmDialog } from "../../lib/dialog";
import AuthedImage from "../../components/AuthedImage";
import PhotoAnnotator from "./PhotoAnnotator";
import { money } from "./types";
import CustomFields, { HELD, isVisible } from "../../components/CustomFields";
import { useCurrencies } from "../../hooks/useCurrencies";
import { example, fieldName, hasPasscode } from "../../lib/itemForm";
import { useTerminology } from "../../lib/useTerminology";
import { reqStar, useFormLayout } from "../../lib/formLayout";
import { useMe, hasFeature } from "../../context/Me";
import { useAssets, useAssetsCheck } from "../../hooks/useAssets";
import ItemNumberBox, { itemNumber, type ItemMatch } from "../../components/ItemNumberBox";
import { autoPrintLabels, autoPrintSticker } from "../../lib/itemSticker";
import NameSuggestInput from "../../components/NameSuggestInput";
import { loadFailed, showDone } from "../../lib/notice";
import { fmtDay } from "../../lib/serverTime";
import { JobSuggestions } from "../../components/sense/Sense";
import { alsoSaved, blankItem, closed, discarded, draftName, draftNumber, extras, isBlank, itemBody, itemDefaults, numberFields, numberProblem, sameNumber, shopNeeds, useNumberMoves, withDefaults, type ItemDraft } from "./create/items";
import { KeptLine } from "../../components/customerBox/parts";
import ItemPanel, { PasscodeInput } from "./create/ItemPanel";
import ItemRow from "./create/ItemRow";
import WorkTab, { lineId, type LineDraft } from "./create/WorkTab";
import ChecklistPick, { useTemplates, type Template } from "./create/ChecklistPick";
import Prepayment, { NO_PREPAY, prepayBody, type Prepay } from "./create/Prepayment";
import { HistoryBody, HistoryPanel, HistorySummary, useCustomerHistory } from "./create/CustomerHistory";

type ClientLite = { id: string; name?: string; phone?: string | null; email?: string | null };
type Emp = { id: string; name: string; in_managers?: boolean; in_assignees?: boolean };
type WOType = { id: string; name: string; color?: string | null; default_asset_type?: string | null; sched_default_duration?: number | null };
type LayoutItem = { ref: string; kind: string; key: string; label: string; visible: boolean; required: boolean; require?: "" | "intake" | "close"; field?: any; /** about the item, in a shop that keeps none */ of_item?: boolean };
type FormLayout = { items: LayoutItem[]; customer_required_from?: string | null };
type Tab = "details" | "work" | "checks";
type Photo = { id: string; url: string };

// Shown when the shop has no job types of its own (no type_id is sent then).
const TYPES = ["Repair", "Diagnostics", "Warranty", "Maintenance"];
const NEED_CUSTOMER = "Choose a customer first, or add a new one.";
const FOLD_KEY = "ros_create_history_folded";
const readFold = () => { try { return localStorage.getItem(FOLD_KEY) === "1"; } catch { return false; } };
const hasMouse = () => typeof window !== "undefined" && !!window.matchMedia?.("(hover: hover) and (pointer: fine)").matches;

const LABEL = "mb-1.5 block text-label font-medium text-ink-secondary";
const INPUT = "glass-input block w-full text-ink-primary";
const THIRD = "col-span-full sm:col-span-2", HALF = "col-span-full sm:col-span-3", FULL = "col-span-full";

/** One field in the form's grid. `name` is how a missing one is found and focused. */
function Cell({ name, className, label, mark, htmlFor, children }: { name: string; className: string; label: string; mark?: ReactNode; htmlFor?: string; children: ReactNode }) {
  return <div data-field={name} className={`min-w-0 ${className}`}>{htmlFor ? <label htmlFor={htmlFor} className={LABEL}>{label}{mark}</label> : <span className={LABEL}>{label}{mark}</span>}{children}</div>;
}

/** One part of the form: its name on the left, its fields on the right (above them on a phone). */
function Block({ title, mark, sub, children }: { title: string; mark?: ReactNode; sub?: string; children: ReactNode }) {
  return (
    <div><section aria-label={title} className="grid gap-x-6 sm:grid-cols-[132px_minmax(0,1fr)]">
      <h3 className="text-base font-semibold leading-[34px] text-ink-primary max-sm:mb-3 max-sm:leading-6">{title}{mark}
        {sub && <span className="block text-label font-normal text-ink-tertiary max-sm:ml-2 max-sm:inline">{sub}</span>}</h3>
      <div className="min-w-0">{children}</div>
    </section></div>
  );
}
const Star = () => <span className="text-rose-600"><span aria-hidden> *</span><span className="sr-only"> required</span></span>;
const Grid = ({ children }: { children: ReactNode }) => <div className="grid grid-cols-2 gap-x-4 gap-y-3.5 sm:grid-cols-6">{children}</div>;

export default function CreateOrderDrawer({ isEstimate: initEstimate, prefillClient, prefillAssignee, prefillScheduledFor, onClose, onCreated }: { isEstimate?: boolean; prefillClient?: ClientLite | null; prefillAssignee?: string; prefillScheduledFor?: string; onClose: () => void; onCreated: () => void }) {
  const term = useTerminology();
  const navigate = useNavigate();
  const { can, me } = useMe();
  const assets = useAssets(), checkAssets = useAssetsCheck();
  const canCustomize = can("can_manage_settings");
  const canCheck = can("can_create_checklist");
  const infoHidden = !can("can_view_client_info");
  const estimate = !!initEstimate;   // set by the button that opened it
  const noun = estimate ? "estimate" : "work order";
  const [tab, setTab] = useState<Tab>("details");

  const [type, setType] = useState("Repair");
  const [woTypes, setWoTypes] = useState<WOType[]>([]);
  const chosenType = woTypes.find((t) => t.name === type);
  const typeId = chosenType?.id || null;
  // Field order / visibility / required for this work-order type (Settings, Forms, Customize).
  const [form, setForm] = useState<FormLayout | null>(null);
  const layout = form?.items || null;
  useEffect(() => {
    if (!typeId) { setForm(null); return; }
    let live = true;
    api.get<FormLayout>(`/forms/layout?form=order&type_id=${typeId}`).then((r) => { if (!live) return; checkAssets(r.items || []); setForm(r.items ? { ...r, items: r.items.filter((i) => !i.of_item) } : null); }).catch(() => { if (live) setForm(null); });
    return () => { live = false; };
  }, [typeId]);

  const [client, setClient] = useState<ClientLite | null>(prefillClient || null);
  const customerBox = useRef<CustomerBoxHandle>(null);
  const [draft, setDraft] = useState<Draft | null>(null);      // someone new being typed in
  // Someone being typed in is who the job is for, even with a customer already chosen before them.
  const halfTyped = !!draft && (!!(draft.name + draft.phone + draft.email).trim() || !!draft.more.length);
  const typedNew = halfTyped && draft.open;      // with the fields closed, they wait for + Customer
  const chosen = typedNew ? null : client;
  const known = useCustomerHistory(chosen?.id || null);
  const [folded, setFolded] = useState(readFold);
  const fold = (f: boolean) => { setFolded(f); try { localStorage.setItem(FOLD_KEY, f ? "1" : "0"); } catch { /* private mode: it just isn't remembered */ } };
  const [historyOpen, setHistoryOpen] = useState(false);

  const [priority, setPriority] = useState(0);
  const [managerId, setManagerId] = useState(""); const [assigneeId, setAssigneeId] = useState(prefillAssignee || "");
  const [scheduled, setScheduled] = useState(prefillScheduledFor || ""); const [durationPick, setDuration] = useState<number | null>(null);
  // The job type's usual length (Settings) until another is chosen; 0 for a shop with no job types.
  const duration = durationPick ?? chosenType?.sched_default_duration ?? 0;
  const [complaint, setComplaint] = useState("");
  const [woCustom, setWoCustom] = useState<Record<string, any>>({});
  const autofilled = useRef("{}");     // what the shop's rules filled in, so it isn't taken for typing
  // What the customer says is wrong: the complaint box, or (when a shop's form asks for it in
  // its own text fields, e.g. "Fault reported") those fields. Drafting and suggestions read this.
  const issueText = () => complaint.trim() || Object.values(woCustom).filter((v) => typeof v === "string" && v.trim()).join(". ");

  const groups = term.groups.length ? term.groups.map((g) => g.label) : ["Device", "Vehicle", "Equipment"];
  const usual = chosenType?.default_asset_type;
  const groupOf = (r: ItemDraft) => (r.group && groups.includes(r.group) ? r.group : usual && groups.includes(usual) ? usual : groups[0]);
  // The items on this job. One is open in the form; with "Several items per job" the others are rows.
  const [rows, setRows] = useState<ItemDraft[]>(() => [blankItem()]);
  const [openId, setOpenId] = useState(rows[0].id);
  const cur = rows.find((r) => r.id === openId) || rows[rows.length - 1];
  const many = rows.length > 1;
  const own = !!term.identifier?.own;      // garments, jewelry: no number to ask for
  const blank = (r: ItemDraft) => isBlank(r, own);
  // Bound to the item it was drawn for: a number that arrives late still lands on the right one, and
  // never over what its full form has filled in since.
  const set = (p: Partial<ItemDraft>) => setRows((all) => all.map((r) => (r.id === cur.id && r.full === cur.full ? { ...r, ...p } : r)));
  const { brand, model, serial, passcode, item, taken, newOwner } = cur;
  const group = groupOf(cur);
  // The whole item form, over this one, for the item it was opened on.
  const [panelFor, setPanelFor] = useState<string | null>(null);
  const deviceLayout = useFormLayout("device", assets);
  const defaults = useRef<Record<string, any>>({});      // what the shop's rules fill in on a new item
  const newItem = (): ItemDraft => withDefaults(blankItem(), defaults.current);
  useEffect(() => {
    if (!assets) return;
    itemDefaults().then((v) => {
      defaults.current = v;
      setRows((all) => all.map((x) => withDefaults(x, v)));
    }).catch(() => { /* silent: a filled-in value is only a suggestion */ });
  }, [assets]);
  const deviceId = item?.id || null;       // an item the shop already has: the job goes on it, with its history
  const given = serial.trim() ? "" : taken;    // a serial typed under More details is the item's own
  const [wrongFor, setWrongFor] = useState("");      // the item whose problem was typed: its box stays while it is the only one left
  const [itemsClient, setItemsClient] = useState(false);   // the customer was filled in by the item
  const others = (id: string) => rows.filter((r) => r.id !== id);
  // An item brought the customer, and none of the items left is theirs: the customer goes with it.
  const broughtBy = (left: ItemDraft[]) => itemsClient && !left.some((r) => r.item?.client && r.item.client.id === client?.id);
  function letGo(left: ItemDraft[]) { if (broughtBy(left)) { setClient(null); setItemsClient(false); } }
  function pickExisting(m: ItemMatch, panel?: ItemDraft) {
    const twin = rows.findIndex((r) => r.id !== cur.id && r.item?.id === m.id);
    if (twin >= 0) { setErr(`${draftName(rows[twin])} is already item ${twin + 1} on this ${noun}.`); return; }
    const keep = typedNew || (!!client && !broughtBy(others(cur.id)));    // a customer staff chose, or is typing in, is kept
    clearItem(); set({ item: m, brand: m.brand || "", model: m.model || "", ...(panel ? { newOwner: panel.newOwner, passcode: panel.passcode, full: panel.full } : {}) });
    if (!keep && m.client) { setClient({ id: m.client.id, name: m.client.name, phone: m.client.phone || undefined }); setItemsClient(true); }
  }
  function clearItem() {
    setPanelFor(null);
    letGo(others(cur.id));
    const { id, group: _g, passcode: _p, full: _f, wrong: _w, ...details } = newItem();
    set(details);
  }
  // Going to another item leaves an empty one behind.
  function openItem(id: string) { setRows((all) => all.filter((r) => r.id === id || !blank(r))); setOpenId(id); setErr(null); focusItem(); }
  // The keyboard goes on from the item that is open now, or from "Another" when one is left.
  const focusItem = () => { setTimeout(() => (sheet.current?.querySelector<HTMLElement>("[data-item-head]") || sheet.current?.querySelector<HTMLElement>("[data-item-add] button"))?.focus()); };
  function addItem() {
    const bad = beforeNext(cur);
    if (bad) { complain(bad, true); return; }
    const next = newItem();
    setRows((all) => [...all, next]); setOpenId(next.id); setErr(null); showField("asset");
  }
  function removeItem(id: string) {
    const left = others(id);
    letGo(left);
    setRows(left); if (id === cur.id) setOpenId(left[left.length - 1].id);
    setErr(null); focusItem();
  }
  function pickCustomer(c: Customer) { setClient(c); setRows((all) => all.map((r) => ({ ...r, newOwner: false }))); setItemsClient(false); setErr(null); }

  const [lines, setLines] = useState<LineDraft[]>([]);
  const [checks, setChecks] = useState<Template[]>([]);
  const templates = useTemplates(typeId, canCheck);
  // Money the customer pays now: saved by the server together with the job, so no job means no money.
  const takesMoney = !estimate && can("can_take_payments");
  const [prepay, setPrepay] = useState<Prepay>(NO_PREPAY);
  const [emps, setEmps] = useState<Emp[]>([]);
  const [busy, setBusy] = useState(false);
  const sending = useRef(false);    // state lags a fast second click; this doesn't
  const [drafting, setDrafting] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const missingErr = useRef<string | null>(null);     // the last "fill this in" message: it goes once that is filled in
  const oneItem = useRef(false);     // it was about the open item only
  // Intake condition photos: uploaded to /api/media at pick time; ids ride along on create.
  const [intakePhotos, setIntakePhotos] = useState<Photo[]>([]);
  const [annoPhoto, setAnnoPhoto] = useState<Photo | null>(null);
  const [upBusy, setUpBusy] = useState(false);
  const fileBox = useRef<HTMLInputElement>(null);
  const sheet = useRef<HTMLDivElement>(null);
  async function saveMarkup(origId: string, dataUrl: string) {
    try {
      // 144dg — keep the original intake shot; add the marked copy alongside (no order yet to link to).
      const r = await api.post<any>("/media", { data: dataUrl, name: "markup.jpg", mime: "image/jpeg" });
      setIntakePhotos((cur) => {
        const i = cur.findIndex((p) => p.id === origId);
        if (i < 0) return [...cur, { id: r.id, url: r.url }];
        return [...cur.slice(0, i + 1), { id: r.id, url: r.url }, ...cur.slice(i + 1)];
      });
      setAnnoPhoto(null);
    } catch (e: any) { setErr(e.message || "Could not save markup"); }
  }
  async function addIntakePhotos(files: FileList | null) {
    if (!files?.length) return;
    setUpBusy(true);
    try {
      const added: { id: string; url: string }[] = [];
      for (const f of Array.from(files)) {
        const data = await fileForUpload(f);
        const r = await api.post<any>("/media", { data, name: f.name, mime: dataUrlMime(data, f.type) });
        added.push({ id: r.id, url: r.url });
      }
      setIntakePhotos((cur) => [...cur, ...added]);
    } catch (e: any) { setErr(e.message || "Upload failed (file may be too large)"); }
    finally { setUpBusy(false); }
  }

  useEffect(() => { api.get<any>("/staff/employees").then((r) => setEmps(r.items || r || [])).catch(loadFailed("the staff list")); }, []);
  useEffect(() => { api.get<any>("/forms/types").then((r) => { const it: WOType[] = r.items || []; setWoTypes(it); if (it.length) setType((cur) => it.some((t) => t.name === cur) ? cur : it[0].name); }).catch(loadFailed("job types")); }, []);
  // On a computer the cursor starts in the customer box. On a phone the keyboard would cover the form.
  useEffect(() => { if (!prefillClient && hasMouse()) customerBox.current?.focus(); }, []);   // eslint-disable-line react-hooks/exhaustive-deps

  const subtotal = lines.reduce((s, l) => s + (l.price || 0), 0);
  // QA 12-18 M8: the customer's standing discount (parts vs labour, percent or price level) is
  // applied by the server when the job is saved. The server prices the lines the same way here
  // (/orders/price-preview) so the form's total is the saved job's; the discount gets its own
  // line. Kits are priced when they are added to the job, so they count at their list price.
  // A price level above list makes the server's discount negative: the customer pays more, and
  // the form shows that as "Customer price level" so its total is still the saved job's.
  // Taxes are still added on save: this stays a before-tax total.
  const [custDiscount, setCustDiscount] = useState(0);
  const previewSeq = useRef(0);
  const clientId = chosen?.id || null;
  const priced = lines.filter((l) => l.kind !== "bundle");
  const pricedKey = JSON.stringify(priced.map((l) => [l.kind, l.ref_id || null, l.price || 0]));
  useEffect(() => {
    const seq = ++previewSeq.current;
    if (!clientId || !priced.length) { setCustDiscount(0); return; }
    const t = setTimeout(() => {
      api.post<{ discount: number }>("/orders/price-preview", { client_id: clientId, lines: priced.map(lineBody) })
        .then((r) => { if (seq === previewSeq.current) setCustDiscount(Number(r.discount) || 0); })
        .catch(() => { if (seq === previewSeq.current) setCustDiscount(0); });
    }, 250);
    return () => clearTimeout(t);
  }, [clientId, pricedKey]);   // eslint-disable-line react-hooks/exhaustive-deps
  const total = subtotal - custDiscount;

  // Document display currency (optional override; blank = client preference / base).
  const { base, items: curItems, opts: curOpts, multi: multiCurrency } = useCurrencies();
  const [curCode, setCurCode] = useState("");
  // Council M13: one key per attempt at this job, kept until it has gone through, so a double
  // click or a retry after a timeout gets the same job back instead of a second one (as Tekly
  // Go's NewJob does). Each kit expands through its own keyed add-line call.
  const jobKey = useRef(idempotencyKey());
  const bundleKeys = useRef<Record<string, string>>({});
  // A drawer line as the API wants it: products are parts, everything else labour; catalog picks
  // keep their ref_id so stock, cost and the catalog price stay linked.
  const lineBody = (l: LineDraft) => ({
    description: l.description, kind: l.kind, line_type: l.kind === "product" ? "part" : "labour",
    ref_id: l.ref_id || null, qty: 1, unit_price: l.price,
  });

  async function draftLines() {
    if (!issueText()) { await alertDialog("Fill in what the customer reported first."); return; }
    setDrafting(true);
    try {
      const r = await api.post<any>("/ai/estimate/draft", { complaint: issueText(), device: rows.map((r) => [r.brand, r.model].filter(Boolean).join(" ")).filter(Boolean).join(", ") });
      const add = (r.lines || []).map((l: any) => ({ id: lineId(), description: l.description, kind: l.kind === "product" ? "product" : "service", price: l.unit_price || 0, ref_id: l.ref_id || undefined }));
      if (add.length) setLines((ls) => [...ls, ...add]);
      if (r.note) await alertDialog(r.note);   // lines not in the shop's catalog come unpriced
    } catch (e: any) { await alertDialog(e.message || "Couldn't draft lines from the complaint. Add them from the search instead."); }
    finally { setDrafting(false); }
  }

  // ---- Leaving with something typed ----
  const start = useRef({ client: prefillClient?.id || null, assignee: prefillAssignee || "", scheduled: prefillScheduledFor || "" });
  const dirty = (client?.id || null) !== start.current.client || halfTyped
    || !!complaint.trim() || many || !blank(cur)
    || prepay.amount !== "" || prepay.bad || lines.length > 0 || checks.length > 0 || intakePhotos.length > 0 || priority !== 0 || !!managerId
    || assigneeId !== start.current.assignee || scheduled !== start.current.scheduled
    || JSON.stringify(woCustom) !== autofilled.current;
  const dirtyRef = useRef(dirty); dirtyRef.current = dirty;
  const closeRef = useRef(onClose); closeRef.current = onClose;
  const asking = useRef(false);
  const leave = useCallback(async () => {
    if (asking.current || sending.current) return;
    if (dirtyRef.current) {
      asking.current = true;
      const go = await confirmDialog(`What you typed on this ${noun} will be lost.`, { title: `Leave without creating the ${noun}?`, confirmLabel: "Discard", cancelLabel: "Keep editing", danger: true });
      asking.current = false;
      if (!go) return;
    }
    closeRef.current();
  }, [noun]);
  useEffect(() => {
    const warn = (e: BeforeUnloadEvent) => { if (dirtyRef.current) e.preventDefault(); };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, []);

  /** Show the field that needs something, on the tab it lives on. */
  function showField(name: string) {
    setTab("details");
    setTimeout(() => {
      if (name === "client") { customerBox.current?.focus(); return; }
      const el = sheet.current?.querySelector<HTMLElement>(`[data-field="${name}"]`);
      el?.scrollIntoView?.({ block: "center" });
      el?.querySelector<HTMLElement>("input, textarea, select, button")?.focus({ preventScroll: true });
    });
  }

  type Problem = { text: string; field: string; item?: string };
  function complain(p: Problem, only = false) {
    if (p.item && p.item !== cur.id) openItem(p.item);
    missingErr.current = p.text; oneItem.current = only; setErr(p.text); showField(p.field);
  }
  const itemGroup = (r: ItemDraft) => (assets ? groupOf(r) : null);

  async function submit(reopen: boolean) {
    if (sending.current) return;
    const m = missingRequired(); if (m) { complain(m); return; }
    const sent = itemsSent(), said = sent[0].wrong.trim();
    const reported = (complaint.trim() ? complaint : sent.length === 1 && said) || null;     // one item: its problem is what the customer reported
    const words = customerBox.current?.searchText();
    if (words) { setErr(`Choose "${words}" from the list, add them as a new customer, or clear the search.`); showField("client"); return; }
    const paid = takesMoney ? prepayBody(prepay) : null;
    if (typeof paid === "string") { setErr(paid); showField("prepay"); return; }
    // Someone new is saved by the server together with the job, so a refused job leaves nobody behind.
    const fresh = typedNew ? customerBox.current?.readDraft() || null : null;
    if (typedNew && !fresh) { setTab("details"); return; }    // the box says what to fix
    if (halfTyped && !typedNew) {      // closed again before they were added: nobody goes missing unasked
      const who = draft?.name.trim() || "the new customer";
      sending.current = true;
      const go = await confirmDialog(`${draft?.name.trim() || "The new customer"} isn't on this ${noun}, and what you typed about them will be lost.`, { title: `Create without ${who}?`, confirmLabel: "Create without them", cancelLabel: "Keep editing" });
      sending.current = false;
      if (!go) return;
    }
    sending.current = true;
    setBusy(true); setErr(null);
    try {
      const created = await api.postOnce<any>("/orders", {
        client_id: fresh ? null : client?.id || null,
        ...(fresh ? { new_client: contactBody(fresh, fresh.full, fresh.person) } : {}),
        type_id: typeId,
        custom_data: woCustom,
        complaint: reported,
        priority,
        assigned_to_id: assigneeId || null,
        manager_id: managerId || null,
        scheduled_for: scheduled || null,
        duration_min: duration || 60,
        ...itemBody(sent[0], itemGroup(sent[0]), !!(fresh || client), deviceLayout, own),
        ...(sent.length === 1 && said && reported !== said ? { item_complaint: said } : {}),
        ...(sent.length > 1 ? { item_complaint: said || null, more_items: sent.slice(1).map((r) => ({ ...itemBody(r, itemGroup(r), !!(fresh || client), deviceLayout, own), complaint: r.wrong.trim() || null })) } : {}),
        ...(checks.length ? { checklist_template_ids: checks.map((c) => c.id) } : {}),
        intake_photos: intakePhotos.map((p) => p.id),
        is_estimate: estimate,
        ...(paid ? { prepayment: paid } : {}),
        currency_code: curCode || null,
        // Bundles expand into their components only through the add-line endpoint (below).
        lines: lines.filter((l) => l.kind !== "bundle").map(lineBody),
      }, jobKey.current);
      for (const b of lines.filter((l) => l.kind === "bundle")) {
        const k = (bundleKeys.current[b.id] ||= idempotencyKey());
        await api.postOnce(`/orders/${created.id}/lines`, lineBody(b), k);
      }
      jobKey.current = idempotencyKey(); bundleKeys.current = {};   // done: the next job gets fresh keys
      if (!estimate) {
        // label templates set to print on new jobs, then the sticker of an item Tekly just numbered
        const first = sent[0].item, numbered = created.device?.is_generated_serial && !(first && itemNumber(first));
        const ours = sent.flatMap((r, i) => (r.item ? !itemNumber(r.item) : (own || !!r.taken) && !r.serial.trim()) ? [i] : []);
        void autoPrintForJob(created.id).then(() => {
          if (sent.length > 1) { if (ours.length) void autoPrintLabels(created.id, ours); }
          else if (numbered) void autoPrintSticker(created.device.id);
        });
      }
      showDone(`${created.order_number || (estimate ? "Estimate" : "Work order")} created${created.prepayment_total > 0 ? `, ${money(created.prepayment_total)} prepaid` : ""}`, { label: "Open", run: () => navigate(`/orders?open=${created.id}`) });
      onCreated();
      if (!reopen) { closeRef.current(); return; }
      // The next one is usually for the same person: keep the customer, clear the rest.
      const who: ClientLite | null = fresh ? { id: created.client?.id, name: created.client?.name || fresh.name, phone: fresh.phone, email: fresh.email } : client;
      const next = newItem(); setRows([next]); setOpenId(next.id); setItemsClient(false); setClient(who); start.current = { client: who?.id || null, assignee: "", scheduled };
      setComplaint(""); setPriority(0); setAssigneeId(""); setDuration(null); setIntakePhotos([]);
      setPrepay((p) => ({ ...p, amount: "", bad: false })); setLines([]); setChecks([]); setWoCustom({}); autofilled.current = "{}"; setTab("details");
    } catch (e: any) {
      if (fresh) maybeSaved(fresh.person, e);
      if (fresh && refusalOf(e).about === "customer") { setTab("details"); customerBox.current?.refused(e); return; }
      const about = sent.length > 1 ? sent[refusalOf(e).item ?? -1] : undefined;
      if (about) { openItem(about.id); showField("asset"); }
      if (/Idempotency-Key was already used/.test(e.message || "")) { setErr(`This ${noun} may be saved already: the last answer was lost and something here has changed since. Check the ${noun} list before making it again.`); return; }
      setErr(about ? `Item ${sent.indexOf(about) + 1}: ${refusalOf(e).message}` : e.message || "Couldn't create it. Check the fields and try again."); } finally { sending.current = false; setBusy(false); }
  }

  // The number follows the shop's kind of work: a phone shows IMEI, a vehicle VIN, a boat HIN. The
  // others an item can have are in its full form.
  const primaryId = numberFields(term, group)[0];
  useNumberMoves(cur, primaryId.kind, set);

  const rule = (k: string) => (layout || []).find((i) => i.kind === "system" && i.key === k && i.visible);
  const isShown = (k: string) => (k !== "asset" || assets) && (!layout || !!rule(k));
  const closeTag = <span className="ml-1.5 rounded bg-amber-50 px-1.5 py-px text-xs font-medium text-amber-700">Needed to close</span>;
  const mark = (k: string) => (rule(k)?.required ? <Star /> : rule(k)?.require === "close" ? closeTag : null);
  // Without job types there is no form to say otherwise, so a job needs its customer.
  // The shop's own items have none. While a form is loading (or failed to), the server decides.
  const needsClient = !(isShown("asset") && rows.every((r) => r.item?.owner_type === "company")) && (typeId ? !!rule("client")?.required : !woTypes.length);
  // The shop's own field for an unlock code: the item's locked field takes its place on this form.
  // A form without the item part has no such field, so there the shop's own is shown, masked.
  // What goes with the job: not an item opened and left empty, and none when this job type has no item part.
  const itemsSent = () => { const all = many ? rows.filter((r) => !blank(r)) : rows; return isShown("asset") && all.length ? all : [blankItem()]; };
  const codeOf = (r: ItemDraft) => !!r.passcode.trim() || !!r.item?.has_passcode;
  const hasCode = isShown("asset") && codeOf(rows[0]);
  const codeField = (layout || []).find((i) => i.visible && i.kind === "custom" && i.field?.locked_code);

  /** The form's answers as its "show when" rules see them: a locked code counts as filled in. */
  const seen = hasCode ? { ...woCustom, ...Object.fromEntries((layout || []).filter((i) => i.field?.locked_code).map((i) => [i.key, HELD])) } : woCustom;

  const several = !!me?.several_items && isShown("asset");

  /** What this item still needs, or null. */
  function itemProblem(r: ItemDraft): Problem | null {
    if (!isShown("asset")) return null;
    // An item on the form always has a number: its own, or one Teckli gives. Shops that don't
    // track items hide this part of the form (Customize form).
    const none = numberProblem(r, numberFields(term, groupOf(r))[0]);
    if (none) return { text: none, field: "asset", item: r.id };
    const twin = many ? rows.findIndex((x) => x.id !== r.id && sameNumber(x, r)) : -1;
    if (twin >= 0) return { text: `Item ${Math.min(twin, rows.findIndex((x) => x.id === r.id)) + 1} on this ${noun} has the same number. Each item needs its own.`, field: "asset", item: r.id };
    if (many && codeField?.required && isVisible(codeField.field, woCustom) && !codeOf(r)) return { text: `Fill in ${codeField.label}`, field: "passcode", item: r.id };
    // What the shop's own item form requires. Brand and model are here; the rest is in the full form.
    const need = shopNeeds(deviceLayout, r);
    if (need) return { text: need.key === "brand" || need.key === "model" ? need.text : `${need.text} under More details`, field: need.key === "brand" || need.key === "model" ? need.key : "more", item: r.id };
    return null;
  }

  /** What it needs before another one is added: where no number is asked for, at least what it is. */
  const beforeNext = (r: ItemDraft): Problem | null => itemProblem(r)
    || (own && blank(r) ? { text: `Choose a group or describe this ${term.asset.toLowerCase()} first`, field: "model", item: r.id } : null);

  function missingRequired(): Problem | null {
    if (needsClient && !client && !typedNew) return { text: NEED_CUSTOMER, field: "client" };
    const real = rows.filter((r) => !blank(r));      // an empty one is left out, unless there is no other
    for (const r of real.length ? real : [cur]) { const bad = itemProblem(r); if (bad) return bad; }
    const kept = itemsSent();
    const filled: Record<string, boolean> = {
      client: true, asset: true, priority: true, complaint: !!(complaint.trim() || (kept.length === 1 && kept[0].wrong.trim())), manager: !!managerId, assignee: !!assigneeId, scheduled_for: !!scheduled,
    };
    const empty = (v: any) => v === undefined || v === null || (Array.isArray(v) ? !v.length : String(v).trim() === "");
    const miss = (layout || []).filter((i) => i.visible && i.required && (i.kind === "system" ? !filled[i.key]
      : i.kind === "custom" && i.field && i.field.field_type !== "bool" && isVisible(i.field, seen)
        && (i.field.locked_code && isShown("asset") ? !hasCode : empty(woCustom[i.key]))));
    return miss.length ? { text: `Fill in ${miss.map((i) => i.label).join(", ")}`, ...(miss[0].field?.locked_code && isShown("asset") ? { item: rows[0].id } : {}), field: miss[0].field?.locked_code && isShown("asset") ? "passcode" : miss[0].kind === "system" ? miss[0].key : miss[0].ref } : null;
  }

  const missingNow = err && err === missingErr.current ? (oneItem.current ? beforeNext(cur) : missingRequired())?.text : null;
  useEffect(() => { if (err && err === missingErr.current && missingNow !== err) setErr(null); }, [err, missingNow]);

  // ---- The parts of the form, placed by the shop's layout ----
  const select = (id: string, value: string | number, on: (v: string) => void, options: ReactNode, empty = false) =>
    <TeklySelect id={id} value={value} onChange={(e) => on(e.target.value)} className={`${INPUT} ${empty ? "is-empty" : ""}`}>{options}</TeklySelect>;
  const jobFields: Record<string, ReactNode> = {
    complaint: <Cell key="complaint" name="complaint" className={FULL} label="What the customer reported" mark={mark("complaint")} htmlFor="job-complaint">
      <textarea id="job-complaint" value={complaint} onChange={(e) => setComplaint(e.target.value)} rows={2} className={INPUT} placeholder={assets ? example(term.form, "reported", "Screen cracked after a drop, touch still works") : "What needs doing, in their words"} /></Cell>,
    priority: <Cell key="priority" name="priority" className={HALF} label="Priority" mark={mark("priority")} htmlFor="job-priority">
      {select("job-priority", priority, (v) => setPriority(Number(v)), <><option value={0}>Normal</option><option value={1}>High</option><option value={2}>Urgent</option></>)}</Cell>,
    manager: <Cell key="manager" name="manager" className={HALF} label="Manager" mark={mark("manager")} htmlFor="job-manager">
      {select("job-manager", managerId, setManagerId, <><option value="">Choose a manager</option>{emps.filter((e) => e.in_managers !== false).map((e) => <option key={e.id} value={e.id}>{e.name}</option>)}</>, !managerId)}</Cell>,
    assignee: <Cell key="assignee" name="assignee" className={HALF} label="Technician" mark={mark("assignee")} htmlFor="job-technician">
      {select("job-technician", assigneeId, setAssigneeId, <><option value="">Unassigned</option>{emps.filter((e) => e.in_assignees !== false).map((e) => <option key={e.id} value={e.id}>{e.name}</option>)}</>, !assigneeId)}</Cell>,
    scheduled_for: [
      <Cell key="scheduled_for" name="scheduled_for" className={HALF} label="Booked for" mark={mark("scheduled_for")}>
        <DateField mode="datetime" value={scheduled} onChange={setScheduled} label="Booked for" /></Cell>,
      <Cell key="duration" name="duration" className={HALF} label="Duration">
        <div role="group" aria-label="Duration" className="flex items-center gap-2 text-sm text-ink-tertiary">
          <span className="w-16"><input type="number" inputMode="numeric" min={0} max={8} aria-label="Hours" value={Math.floor(duration / 60)} onChange={(e) => setDuration(Math.max(0, Number(e.target.value) * 60 + (duration % 60)))} className={INPUT} /></span>h
          <span className="w-[72px]"><TeklySelect aria-label="Minutes" value={duration % 60} onChange={(e) => setDuration(Math.max(0, Math.floor(duration / 60) * 60 + Number(e.target.value)))} className={INPUT}>
            <option value={0}>00</option><option value={15}>15</option><option value={30}>30</option><option value={45}>45</option></TeklySelect></span>min
        </div></Cell>],
  };
  const unsaved = isShown("asset") ? 0 : rows.filter((r) => !blank(r)).length;      // typed in, then a type without the item part was chosen
  const typeField = <Cell key="type" name="type" className={HALF} label={`${estimate ? "Estimate" : "Work order"} type`} htmlFor="job-type">
    {select("job-type", type, setType, (woTypes.length ? woTypes.map((t) => t.name) : TYPES).map((t) => <option key={t} value={t}>{t}</option>))}
    {unsaved > 0 && <p role="status" className="mt-2 text-label text-amber-800">{unsaved} {(unsaved === 1 ? term.asset : term.assets).toLowerCase()} won't be saved with this {noun} type.</p>}</Cell>;

  const closeIds = (layout || []).filter((i) => i.require === "close" && i.kind === "custom").map((i) => i.ref.slice(3));
  /** The shop's own fields that sit here in its form (`ids`), or all of them when it has no saved order. */
  const ownFields = (which: "fields" | "checks", ids?: string[]) => (typeId && (!ids || ids.length) ? (
    <CustomFields key={`${which}-${ids?.[0] || "all"}`} typeId={typeId} only={ids} closeIds={closeIds} cells={which} value={woCustom} onChange={setWoCustom} creating held={hasCode} codeHere={!isShown("asset")}
      onAutofill={(v) => { autofilled.current = JSON.stringify(v); setWoCustom(v); }} />) : null);

  // On the item's part of the form; in the job's when the shop keeps no items.
  const photosWord = assets ? "Condition photos" : "Photos";
  const addPhotos = <>
    <input ref={fileBox} type="file" accept="image/*" multiple tabIndex={-1} aria-label={photosWord} className="hidden" onChange={(e) => { addIntakePhotos(e.target.files); e.currentTarget.value = ""; }} />
    <ControlButton className="max-sm:h-11" busy={upBusy} icon={<M n="add" c="text-base text-ink-tertiary" />} onClick={() => fileBox.current?.click()}>{upBusy ? "Uploading…" : photosWord}</ControlButton>
  </>;
  const photoList = intakePhotos.length > 0 && (
    <ul aria-label={`${photosWord} added`} className={`${FULL} flex flex-wrap gap-2.5`}>
      {intakePhotos.map((p, i) => (
        <li key={p.id} className="flex flex-col items-center gap-1">
          <button type="button" onClick={() => setAnnoPhoto(p)} aria-label={`Mark up photo ${i + 1}`} title="Mark up" className="rounded-md"><AuthedImage src={p.url} alt="" className="h-16 w-16 rounded-md bg-slate-100 object-cover" /></button>
          <button type="button" onClick={() => setIntakePhotos((cur) => cur.filter((x) => x.id !== p.id))} aria-label={`Remove photo ${i + 1}`} className="hit44 rounded text-xs text-ink-secondary hover:text-rose-600 hover:underline">Remove</button>
        </li>
      ))}
    </ul>
  );

  const itemFor = typedNew ? { id: "", name: draft?.name.trim() || "The new customer" } : client ? { id: client.id, name: client.name } : null;
  const codeMark = codeField?.required && !item?.has_passcode ? <Star /> : codeField?.require === "close" ? closeTag : null;
  const extra = extras(cur, primaryId.kind, deviceLayout), also = alsoSaved(cur, numberFields(term, group), deviceLayout, term.form);
  const coded = hasPasscode(term.form, item?.asset_type || group) || !!passcode;
  /** The full form is done: its item goes back on the row it was opened on, or gives way to the one on file. */
  function fromPanel(d: ItemDraft) {
    setPanelFor(null); setErr(null);
    if (d.item) { pickExisting(d.item, d); return; }
    setRows((all) => all.map((r) => (r.id === d.id ? d : r)));
  }

  const itemBlock = (ids?: string[]) => (
    <Grid>
      <div data-field="asset" className={FULL}>
        <ItemNumberBox key={cur.id} offer={panelFor === cur.id} label={primaryId.label} kind={primaryId.kind} placeholder={primaryId.placeholder}
          value={cur[primaryId.kind]} onChange={(v) => set({ [primaryId.kind]: v })} client={itemFor}
          picked={item} onPick={(m) => pickExisting(m)} onClear={clearItem} given={given} onGiven={(n) => set({ taken: n })} onWaiting={(on) => set({ waiting: on })} type={group} own={primaryId.own}
          newOwner={newOwner} onNewOwner={(on) => set({ newOwner: on })} more={{ label: `Open the full ${term.asset.toLowerCase()} form`, open: () => setPanelFor(cur.id) }} />
      </div>
      <Cell name="group" className={own ? HALF : THIRD} label="Group" htmlFor="item-group">
        {item ? <input id="item-group" readOnly value={item.asset_type || group} className={INPUT} />
          : select("item-group", group, (g) => set({ group: g }), groups.map((g) => <option key={g}>{g}</option>))}</Cell>
      <Cell name="brand" className={own ? HALF : "col-span-1 sm:col-span-2"} label={fieldName(term.form, "brand", "Brand")} mark={!item && reqStar(deviceLayout, "brand")} htmlFor="item-brand">
        {item ? <input id="item-brand" readOnly value={brand} className={INPUT} />
          : <NameSuggestInput key={cur.id} id="item-brand" field="brand" group={group} template={term.key} value={brand} onChange={(v) => set({ brand: v })} className={INPUT} placeholder={example(term.form, "brand", "Samsung")} />}</Cell>
      <Cell name="model" className={own ? FULL : "col-span-1 sm:col-span-2"} label={fieldName(term.form, "model", "Model")} mark={!item && reqStar(deviceLayout, "model")} htmlFor="item-model">
        {item ? <input id="item-model" readOnly value={model} className={INPUT} />
          : own ? <input key={cur.id} id="item-model" autoComplete="off" maxLength={100} value={model} onChange={(e) => set({ model: e.target.value })} className={INPUT} placeholder={example(term.form, "model", "")} />
          : <NameSuggestInput key={cur.id} id="item-model" field="model" brand={brand} group={group} template={term.key} value={model} onChange={(v) => set({ model: v })} className={INPUT} placeholder={example(term.form, "model", "Galaxy S24 Ultra")} />}</Cell>
      {(many || !!cur.wrong || wrongFor === cur.id) && <Cell name="wrong" className={FULL} label="What's wrong with it" htmlFor="item-wrong">
        <input id="item-wrong" value={cur.wrong} maxLength={4000} onChange={(e) => { set({ wrong: e.target.value }); setWrongFor(cur.id); }} className={INPUT} placeholder={example(term.form, "problem", "Screen cracked")} /></Cell>}
      {coded && <Cell name="passcode" className={HALF} label={`${term.asset === "Asset" ? "Device" : term.asset} passcode`} htmlFor="intake-passcode"
        mark={codeMark}>
        <PasscodeInput key={cur.id} id="intake-passcode" value={passcode} onChange={(v) => set({ passcode: v })} />
      </Cell>}
      {!many && ownFields("fields", ids)}
      <div className={`${FULL} flex flex-wrap items-center gap-x-6 gap-y-2`}>
        {!many && addPhotos}
        {!many && ownFields("checks", ids)}
{!item && <span data-field="more" className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1">
          <button type="button" onClick={() => setPanelFor(cur.id)} className="hit44 rounded text-sm font-medium text-primary hover:underline">More details</button>
          {extra && !also.length && <span className="min-w-0 truncate text-label text-ink-tertiary">{extra}</span>}
          {!!also.length && <KeptLine names={also} onDiscard={() => { set(discarded(cur, numberFields(term, group))); showField("more"); }} />}</span>}
      </div>
      {!many && photoList}
    </Grid>
  );
  // Photos and the shop's own job fields are kept once per job, so with several items they sit under
  // the list and not inside one of them.
  const itemsBlock = (ids?: string[]) => (several || many ? <>
    {!many ? itemBlock(ids) : (
      <ol className="border-t border-hairline">
        {rows.map((r, i) => (
          <ItemRow key={r.id} n={i + 1} name={draftName(r, own ? groupOf(r) : term.asset)} number={r.item ? itemNumber(r.item) : draftNumber(r)} wrong={r.wrong}
            open={r.id === cur.id} onOpen={() => openItem(r.id)} onRemove={() => removeItem(r.id)}>{r.id === cur.id && itemBlock()}</ItemRow>
        ))}
      </ol>
    )}
    <div data-item-add className={`flex flex-wrap items-center gap-x-3.5 gap-y-2 pt-3.5 ${many ? "" : "mt-4 border-t border-hairline"}`}>
      <ControlButton className="max-sm:h-11" disabled={rows.length >= 50} icon={<M n="add" c="text-base" />} onClick={addItem}>Another {term.asset.toLowerCase()}</ControlButton>
      {many && <span role="status" className="text-label text-ink-tertiary">{rows.length} on this {estimate ? "estimate" : "job"}</span>}
    </div>
    {many && <div className="mt-4 border-t border-hairline pt-4"><p className="mb-3 text-label text-ink-tertiary">Kept once, for the whole {estimate ? "estimate" : "job"}</p><Grid>
      {ownFields("fields", ids)}
      <div className={`${FULL} flex flex-wrap items-center gap-x-6 gap-y-2`}>{addPhotos}{ownFields("checks", ids)}</div>
      {photoList}
    </Grid></div>}
  </> : itemBlock(ids));

  const from = form?.customer_required_from;
  const owes = known.history?.balance;
  const moneyLine = owes == null ? null : owes > 0 ? <span className="font-medium text-amber-800">Owes {money(owes)}</span> : <span className="text-emerald-700">Nothing owed</span>;
  const customerBlock = <>
    <CustomerBox ref={customerBox} frame="form" customer={client ? { id: client.id, name: client.name || "Customer", phone: client.phone, email: client.email } : null}
      canEdit canCreate={can("can_create_clients")} infoHidden={infoHidden} server={contactsServer} onChanged={(c) => pickCustomer(c)}
      onDraft={setDraft} savedWith={noun} money={moneyLine} />
    <HistorySummary known={known} deviceId={deviceId} always={folded} onOpen={() => setHistoryOpen(true)} />
    {from && !client && !typedNew && <p className="mt-2 text-label text-ink-secondary">From {fmtDay(from)}, every {type.toLowerCase()} job will need a customer.{canCustomize && " You can change this in Customize form."}</p>}
  </>;

  /** The shop's order is kept: neighbours of the same part share it, and the shop's own fields join the part they follow. */
  function renderForm() {
    type Part = { title: "client" | "asset" | "job"; keys: string[]; ids: string[]; cells: ReactNode[] };
    const parts: Part[] = [];
    const open = (t: Part["title"]) => { const last = parts[parts.length - 1]; if (last?.title === t) return last; const p: Part = { title: t, keys: [], ids: [], cells: [] }; parts.push(p); return p; };
    const order: LayoutItem[] = layout || ["client", "asset", "complaint", "priority", "manager", "assignee", "scheduled_for"].map((key) => ({ ref: `sys:${key}`, kind: "system", key, label: key, visible: true, required: false }));
    let run: string[] = [];
    // Without items, the shop's own fields that sat with the item (before any job field) go last in the job.
    const later: string[] = [];
    const own = (ids: string[]) => [ownFields("fields", ids), <div key={`checks-${ids[0]}`} className={`${FULL} flex flex-wrap items-center gap-x-6 empty:hidden`}>{ownFields("checks", ids)}</div>];
    const flush = () => {
      if (!run.length) return;
      const last = parts[parts.length - 1];
      if (!assets && last?.title !== "job") { later.push(...run); run = []; return; }
      if (last?.title === "asset") last.ids.push(...run);
      else open(last?.title === "client" ? "job" : last?.title || "job").cells.push(...own(run));
      run = [];
    };
    for (const it of order) {
      if (!it.visible || (it.key === "asset" && !assets)) continue;
      if (it.kind !== "system") { run.push(it.ref.slice(3)); continue; }
      flush();
      if (it.key === "client" || it.key === "asset") open(it.key);
      else if (jobFields[it.key]) { const p = open("job"); p.keys.push(it.key); p.cells.push(jobFields[it.key]); if (it.key === "complaint") p.cells.push("type-here"); }
    }
    flush();
    // The type sits after what the customer reported, or first in the job when a shop hides that.
    const jobs = parts.filter((p) => p.title === "job");
    const home = jobs.find((p) => p.cells.includes("type-here")) || jobs[0] || open("job");
    const at = home.cells.indexOf("type-here");
    if (at >= 0) home.cells[at] = typeField; else home.cells.unshift(typeField);
    if (later.length) home.cells.push(...own(later));
    const blocks = parts.map((p, i) => (
      p.title === "client" ? <Block key="client" title="Customer" mark={needsClient ? <Star /> : mark("client")} sub={needsClient || rule("client")?.require === "close" ? undefined : "Optional"}>{customerBlock}</Block>
        : p.title === "asset" ? <Block key="asset" title={many ? term.assets : term.asset}>{itemsBlock(layout ? p.ids : undefined)}</Block>
          : <Block key={`job-${i}`} title={p === home ? "Job" : "Other details"}><Grid>{p.cells}{!layout && ownFields("fields")}
            {p === home && !assets && <><div key="photos" className={FULL}>{addPhotos}</div>{photoList}</>}</Grid></Block>
    ));
    return takesMoney ? [...blocks, <Block key="prepay" title="Prepayment"><Prepayment value={prepay} onChange={setPrepay} currency={multiCurrency ? base?.code : undefined} /></Block>] : blocks;
  }

  const subWork = lines.length ? `${lines.length} added, ${money(total)}` : "Optional, add any time";
  const tabs: { id: Tab; label: string; sub: string }[] = [
    { id: "details", label: "Details", sub: assets ? `Customer, ${term.asset.toLowerCase()}, job` : "Customer, job" },
    { id: "work", label: "Work & parts", sub: subWork },
    ...(canCheck ? [{ id: "checks" as Tab, label: "Checklists", sub: checks.length ? `${checks.length} added` : "Optional" }] : []),
  ];
  const badge = estimate && <span className="inline-flex h-6 items-center whitespace-nowrap rounded bg-amber-100 px-2 text-label font-medium text-amber-900">Not billed until approved</span>;
  const onJob = rows.flatMap((r) => (r.item ? [r.item.id] : []));
  function useDevice(m: ItemMatch) {
    setHistoryOpen(false); setTab("details");
    if (!several || blank(cur)) { pickExisting(m); return; }
    // Something is typed for the open item: this one is another item, and that one keeps its words.
    if (rows.length >= 50) { setErr(`This ${noun} has 50 items, the most it can hold.`); return; }
    const next = { ...blankItem(), item: m, brand: m.brand || "", model: m.model || "" };
    setRows((all) => [...all, next]); openItem(next.id);
  }

  return (
    <>
    <Drawer label={`New ${noun}`} onClose={leave} size="form" z={45} flush
      aside={<HistoryPanel known={known} draft={chosen || !draft?.open ? null : draft} name={chosen?.name} deviceId={deviceId} used={onJob} onUse={isShown("asset") ? useDevice : undefined} folded={folded} onFold={fold} />}
      header={
        <header className="shrink-0 px-7 pt-5 max-sm:px-4">
          <div className="mb-5 flex items-center justify-between gap-3">
            <div className="flex min-w-0 flex-wrap items-center gap-x-2.5 gap-y-1">
              <h2 className="text-[22px] font-semibold leading-8 tracking-tight text-ink-primary">New {noun}</h2>{badge}
            </div>
            <div className="flex shrink-0 items-center gap-4">
              {canCustomize && typeId && (
                <a href={`/settings?section=forms&form=type:${typeId}`} target="_blank" rel="noopener" title="Reorder, add or hide fields on this form" aria-label="Customize form"
                  className="hit44 flex items-center gap-1.5 rounded text-sm font-medium text-ink-tertiary hover:text-ink-primary"><M n="tune" c="text-base" />Customize<span className="-ml-0.5 max-sm:hidden">form</span></a>
              )}
              <button type="button" aria-label="Close" onClick={leave} className="hit44 -mr-1.5 grid h-8 w-8 place-items-center rounded-md text-ink-tertiary hover:bg-slate-100 hover:text-ink-primary"><M n="close" c="text-xl" /></button>
            </div>
          </div>
          <Tabs label="Parts of this form" tabs={tabs} value={tab} onChange={setTab} />
        </header>
      }
      footer={<>
        {/* Errors sit just above the buttons, where the person is looking, not at the end of a long form. */}
        {err && (
          <div role="alert" className="flex w-full items-start gap-2 text-sm text-rose-700">
            <M n="error" c="mt-0.5 text-base" /><span className="min-w-0 flex-1">{err}</span>
            <button type="button" aria-label="Dismiss" onClick={() => setErr(null)} className="hit44 rounded text-ink-tertiary hover:text-ink-primary"><M n="close" c="text-base" /></button>
          </div>
        )}
        <ControlButton variant="main" className="max-sm:h-11 max-sm:px-4" busy={busy} onClick={() => submit(false)}>{busy ? "Creating…" : `Create ${noun}`}</ControlButton>
        <button type="button" disabled={busy} onClick={() => submit(true)} className={controlClass("plain", false, "max-sm:hidden")}>Save and create another</button>
        {!estimate && <AutoPrintPicker event="create" className={controlClass("plain", false, "max-sm:hidden")} />}
        <ControlButton className="ml-auto max-sm:h-11" onClick={leave}>Cancel</ControlButton>
      </>}>
        <div ref={sheet} className="form-sheet px-7 max-sm:px-4">
          {/* Every tab stays in place while another is open, so nothing typed is lost by looking around. */}
          <div role="tabpanel" aria-labelledby="tab-details" hidden={tab !== "details"}><div className="flat-sheet">{renderForm()}</div></div>
          <div role="tabpanel" aria-labelledby="tab-work" hidden={tab !== "work"}>
            <WorkTab lines={lines} setLines={setLines} canOwnLine={can("can_add_custom_service")} subtotal={subtotal} discount={custDiscount}
              draft={hasFeature(me, "ai_estimates") ? { busy: drafting, run: draftLines } : undefined}
              suggestions={<JobSuggestions complaint={issueText()} deviceId={rows[0].item?.id || null}
                onAdd={(i) => setLines((ls) => [...ls, { id: lineId(), description: i.description, kind: i.kind, price: i.price }])} />}
              currency={multiCurrency ? { code: curCode, set: setCurCode, opts: curOpts, doc: curItems.find((c) => c.code === curCode), base: base?.code } : undefined} />
          </div>
          {canCheck && <div role="tabpanel" aria-labelledby="tab-checks" hidden={tab !== "checks"}>
            <ChecklistPick templates={templates} picked={checks} onPicked={setChecks} noun={estimate ? "estimate" : "job"} canSetUp={canCustomize} /></div>}
        </div>
    </Drawer>
    {panelFor === cur.id && !item && (
      <ItemPanel start={cur} group={group} groups={groups} layout={deviceLayout} client={itemFor} passcodeMark={codeMark}
        check={(d) => itemProblem(d)?.text || null} onSave={fromPanel} onClose={(began, left) => { setPanelFor(null); setRows((all) => all.map((r) => (r.id === began.id ? closed(r, began, left) : r))); }} />
    )}
    {annoPhoto && <PhotoAnnotator src={annoPhoto.url} onSave={(d) => saveMarkup(annoPhoto.id, d)} onClose={() => setAnnoPhoto(null)} />}
    {historyOpen && chosen && (
      <Drawer title={chosen.name} label="Customer history" onClose={() => setHistoryOpen(false)} size="sm" z={55} flush>
        <div className="px-5 pb-8"><HistoryBody known={known} draft={null} deviceId={deviceId} used={onJob} onUse={isShown("asset") ? useDevice : undefined} /></div>
      </Drawer>
    )}
    </>
  );
}
