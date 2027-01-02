import { humanize } from "../../lib/humanize";
import TeklySelect from "../../components/TeklySelect";
import ControlButton from "../../components/ControlButton";
import FloatingMenu from "../../components/FloatingMenu";
import { BODY, HEAD, LoadFailed } from "../../components/Sheet";
import { Fragment, useEffect, useRef, useState } from "react";
import { M } from "../../components/Shell";
import { api, idempotencyKey, openAuthedDoc } from "../../api/client";
import DateField from "../../components/DateField";
import { money } from "./types";
import { confirmDialog } from "../../lib/dialog";
import { fmtDay } from "../../lib/serverTime";
import { useShopTz } from "../../lib/shopTime";
import { loadFailed } from "../../lib/notice";
import SerialEntry from "../../components/SerialEntry";
import PasteImport, { ImportedLine } from "./PasteImport";
import { knownCost } from "./pasteMap";
import { useMe } from "../../context/Me";
import BinScanField, { ScannedBin } from "../../components/BinScanField";
import { BinSelect } from "../../components/BinPicker";
import { useBinsEnabled, useLocationBins } from "../../hooks/useBins";
import { Badge, type BadgeTone } from "../../components/Card";
import { Fact, INPUT, LABEL, SheetSection } from "../orders/jobSheet";
import { TEXT_BTN } from "../timesheets/parts";
import { ProductSelect, useProducts } from "./products";
import { Facts, Lines, MissedScans, Said, SheetDrawer, maybeSaved, shopDay, type Missed } from "./ui";
import { fileForUpload } from "../../lib/media";

/** One purchase order: what was ordered, what has arrived, and the next step. */
type Line = { id: string; part_id: string; part?: string; qty_ordered: number; qty_received: number; unit_cost: number; serialized?: boolean };
type Charge = { label: string; amount: number };
type Match = {
  status: "pending" | "unbilled" | "matched" | "variance";
  ordered_qty: number; received_qty: number; qty_variance: number;
  expected_cost: number; invoiced_total?: number | null; price_variance?: number | null;
};
type WfStatus = { key: string; name: string; color: string; status_group: string };
type PODetail = {
  id: string; po_number?: string; status?: string; workflow_status?: string | null; on_credit?: boolean;
  supplier_invoice_no?: string | null; supplier_invoice_date?: string | null; notes?: string | null;
  supplier_invoice_total?: number | null; match?: Match;
  supplier_invoice_file?: { id: string; url: string; name?: string } | null;
  charges?: Charge[]; charges_to_cost?: boolean; alloc_basis?: string;
  shipment_freight?: number; freight_capitalised?: number;
  expected_at?: string | null; ordered_at?: string | null; received_at?: string | null;
  subtotal?: number; charges_total?: number; total?: number; editable?: boolean;
  lines: Line[]; supplier?: { id: string; name?: string; balance?: number };
  // H-37 — spend-approval state (only meaningful when the limit is on)
  approval?: { /** left out for a role that can't see costs */ limit?: number; over: boolean; needs: boolean; pending: boolean; /** asked while receiving (else: to send it) */ delivery?: boolean; /** what that delivery makes the order cost */ on_receipt?: number | null; /** shipping typed with the delivery that had to be approved */ freight?: number; requested_by?: string | null; can_approve: boolean };
};

// A bare shop date as-is; a timestamp in the viewer's clock. Always "Oct 29, 2026".
const d = shopDay;

export default function PODrawer({ poId, onClose, onChanged }: { poId: string; onClose: () => void; onChanged: () => void }) {
  useShopTz();                   // its dates are the shop's days
  const [po, setPo] = useState<PODetail | null>(null);
  const [recv, setRecv] = useState<Record<string, number>>({});
  const now = useRef(recv); now.current = recv;
  // 16b: serial-tracked lines are received by scanning each unit's serial / IMEI
  const [serials, setSerials] = useState<Record<string, string[]>>({});
  const [serState, setSerState] = useState<Record<string, { blocked: number; checking: boolean }>>({});
  const [inv, setInv] = useState("");
  const [busy, setBusy] = useState(false);
  const [toast, setToast] = useState<string | null>(null);
  // A refusal (blank cost, a serial still needed, a server error) shows as a red message that stays
  // put inside the drawer, above the buttons, until the next try or a change — a toast at the foot
  // of the drawer is hidden behind the taller footer on a phone, so the action looks like it did nothing.
  const [err, setErr] = useState<string | null>(null);
  // edit mode + send
  const [editing, setEditing] = useState(false);
  const [ed, setEd] = useState<any>(null);           // editable working copy
  const pool = useProducts([], { on: editing });
  const [menu, setMenu] = useState<"" | "send" | "stage">("");
  const [loadErr, setLoadErr] = useState(false);
  const recvKey = useRef(idempotencyKey());      // one delivery: a double click or a retry lands it once
  const [pipeline, setPipeline] = useState<WfStatus[]>([]);   // configurable PO workflow stages
  const [receipts, setReceipts] = useState<{ id: string; part: string; qty: number; unit_cost: number | null; by?: string | null; at: string }[]>([]);
  const [scan, setScan] = useState("");

  /** Read the order again. What was typed to receive stays, except on the first load and once it has been received (`fresh`). */
  const was = useRef<Record<string, number>>({});        // what was still to come on each line, last time
  function load(fresh = false) {
    setLoadErr(false);
    api.get<PODetail>(`/inventory/po/${poId}`).then((p) => {
      setPo(p);
      // each line starts at what is still to come
      const left: Record<string, number> = Object.fromEntries(p.lines.map((l) => [l.id, l.serialized ? 0 : Math.max((l.qty_ordered || 0) - (l.qty_received || 0), 0)]));
      const before = was.current; was.current = left;
      if (fresh) {
        setInv(p.supplier_invoice_total != null ? String(p.supplier_invoice_total) : "");
        setRecv(left); setSerials({}); setSerState({});
        setShipFreight(p.approval?.freight ? String(p.approval.freight) : "");
      } else setRecv((r) => Object.fromEntries(Object.entries(left).map(([id, n]) => [id, r[id] === undefined || r[id] === before[id] ? n : Math.min(r[id], n)])));
    }).catch(() => setLoadErr(true));
    api.get<any>(`/inventory/po/${poId}/receipts`).then((r) => setReceipts(r.items || [])).catch(loadFailed("purchase order receipts"));
  }
  useEffect(() => load(true), [poId]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { api.get<any>("/statuses?record_type=purchase_order").then((r) => setPipeline(r.items || [])).catch(loadFailed("statuses")); }, []);
  const flash = (m: string) => { setToast(m); setTimeout(() => setToast(null), 4000); };
  // A refusal the user must read and act on: red, persistent, announced to screen readers.
  const fail = (m: string) => { setErr(m); setToast(null); };

  function startEdit() {
    if (!po) return;
    setEd({
      supplier_invoice_no: po.supplier_invoice_no || "", supplier_invoice_date: po.supplier_invoice_date || "",
      expected_at: (po.expected_at || "").slice(0, 10), notes: po.notes || "", on_credit: !!po.on_credit,
      charges_to_cost: !!po.charges_to_cost, alloc_basis: po.alloc_basis || "value",
      charges: (po.charges || []).map((c) => ({ ...c })),
      lines: po.lines.map((l) => ({ id: l.id, part_id: l.part_id, qty_ordered: l.qty_ordered, unit_cost: l.unit_cost, qty_received: l.qty_received })),
    });
    setEditing(true);
  }
  const edSet = (patch: any) => { setErr(null); setEd((e: any) => ({ ...e, ...patch })); };
  const edLine = (i: number, patch: any) => { setErr(null); setEd((e: any) => ({ ...e, lines: e.lines.map((l: any, j: number) => j === i ? { ...l, ...patch } : l) })); };
  const { can } = useMe();
  // B6: a role that can't see prices never sends a cost, so editing just a quantity can't wipe the
  // stored price (the server keeps it when the field is omitted).
  const canCost = can("can_view_purchase_price");
  // The server's rights: changing and receiving an order is "Manage inventory", sending one is "Create purchase orders".
  const canManage = can("can_manage_inventory"), canSend = can("can_create_purchase_orders");
  const [pasting, setPasting] = useState(false);   // 13b: paste the supplier's sheet into this PO
  function edImport(lines: ImportedLine[]) {
    pool.add(lines.filter((l) => !pool.get(l.part_id)).map((l) => ({ id: l.part_id, name: l.name, cost_price: l.cost ?? undefined })));
    setEd((e: any) => ({ ...e, lines: [...e.lines.filter((l: any) => l.part_id), ...lines.map((l) => ({ part_id: l.part_id, qty_ordered: l.qty, unit_cost: l.cost }))] }));
    setPasting(false);
  }
  const edAddLine = () => setEd((e: any) => ({ ...e, lines: [...e.lines, { part_id: "", qty_ordered: 1, unit_cost: "" }] }));
  const edDelLine = (i: number) => setEd((e: any) => ({ ...e, lines: e.lines.filter((_: any, j: number) => j !== i) }));
  const edCharge = (i: number, patch: any) => setEd((e: any) => ({ ...e, charges: e.charges.map((c: any, j: number) => j === i ? { ...c, ...patch } : c) }));
  const edAddCharge = () => setEd((e: any) => ({ ...e, charges: [...(e.charges || []), { label: "Shipping", amount: 0 }] }));
  const edDelCharge = (i: number) => setEd((e: any) => ({ ...e, charges: e.charges.filter((_: any, j: number) => j !== i) }));

  async function saveEdit() {
    if (!po || !ed) return;
    const odd = ed.lines.find((l: any) => l.part_id && !(Number(l.qty_ordered) > 0));
    if (odd) { fail(`Type a quantity of ${nameOf(odd)} above zero, or remove the line.`); return; }
    const lines = ed.lines.filter((l: any) => l.part_id)
      // B6: a blank line cost stays blank (null) so the server falls back to the product's average
      // cost on receipt — never coerced to 0, which would book the goods as free. A typed 0 is a free line.
      .map((l: any) => {
        // B6 #5: a NEW line (manually added, or brought in by paste) always carries its own cost, blank
        // included — matching New PO, where a role that can't see prices can still type or paste a cost.
        // Only an EXISTING line edited by such a role leaves the cost field out, so its stored cost
        // (which that role can't see and so can't have changed) is kept rather than cleared.
        const sendCost = canCost || !l.id;
        return { id: l.id, part_id: l.part_id, qty_ordered: Number(l.qty_ordered),
          ...(sendCost ? { unit_cost: (l.unit_cost === "" || l.unit_cost == null) ? null : Math.max(0, Number(l.unit_cost) || 0) } : {}) };
      });
    if (lines.length === 0) { fail("Add at least one line"); return; }
    setErr(null);
    setBusy(true);
    try {
      await api.patch(`/inventory/po/${po.id}`, {
        supplier_invoice_no: ed.supplier_invoice_no || null,
        supplier_invoice_date: ed.supplier_invoice_date || null,
        expected_at: ed.expected_at || null, notes: ed.notes || null,
        on_credit: ed.on_credit,
        // Charges are prices: a role that doesn't see them doesn't send them, and they stay as they are.
        ...(canCost ? { charges_to_cost: ed.charges_to_cost, alloc_basis: ed.alloc_basis, charges: (ed.charges || []).filter((c: any) => (c.label || "").trim() || c.amount).map((c: any) => ({ label: c.label || "Charge", amount: Number(c.amount) || 0 })) } : {}),
        lines,
      });
      flash("Saved"); setEditing(false); setEd(null); onChanged(); load();
    } catch (e: any) { fail(e.message || "Couldn't save"); } finally { setBusy(false); }
  }

  const sendKeys = useRef<Record<string, string>>({});      // a second press after a lost reply sends nothing twice
  async function sendPo(channel: string) {
    if (!po) return;
    setMenu(""); setErr(null); setBusy(true);
    const key = (sendKeys.current[channel] ||= idempotencyKey());
    try {
      const r = await api.postOnce<any>(`/inventory/po/${po.id}/send`, { channel }, key);
      delete sendKeys.current[channel];          // answered: the next press is a new message
      // The server says what really happened (sent | not_set_up | failed), in words to show as they are.
      if (r.status === "sent") { flash(r.message || `Sent to the supplier${r.to ? ` (${r.to})` : ""}.`); onChanged(); load(); }
      else fail(r.message || "It wasn't sent. Try again.");
    } catch (e: any) {
      fail(e.message || "Couldn't send");
      if (e?.status === 403) load();      // sent for approval: show that
    } finally { setBusy(false); }
  }

  const prodName = (id: string) => pool.get(id)?.name || po?.lines.find((l) => l.part_id === id)?.part || "Product";
  const nameOf = (l: { part_id: string; part?: string }) => l.part || prodName(l.part_id);

  // barcode receiving: scan a code, the server says what it is (SKU, barcodes, UPC / EAN forms), +1 on that line
  const [missed, setMissed] = useState<Missed[]>([]), missId = useRef(0);
  const clearMissed = (id: number) => setMissed((m) => m.filter((x) => x.id !== id));
  async function onScan(code: string) {
    if (!code.trim() || !po) return;
    setScan("");                                  // at once, so the next scan starts in an empty box
    let hit: any;
    try { hit = await api.post<any>("/scan/resolve", { code: code.trim() }); }
    catch (e: any) {      // no answer isn't "no such product": keep the scan until it is tried again or cleared
      setMissed((m) => [...m, { id: ++missId.current, code: code.trim(), why: e?.status ? "Couldn't look it up." : e?.message || "Couldn't look it up." }]);
      return;
    }
    // ii144c: a bin label says where this delivery is being put away
    if (hit?.type === "bin" && (!(po as any).location_id || hit.location_id === (po as any).location_id)) {
      setRecvBin({ id: hit.id, name: hit.label }); flash(`Putting away into bin ${hit.label}`); return;
    }
    const line = hit?.type === "product" && po.lines.find((l) => l.part_id === hit.id);
    if (!line) { flash(`No line on this PO matches "${code}"`); return; }
    if (line.serialized) { flash(`${nameOf(line)} is tracked by serial. Scan each unit's serial in the box under it.`); return; }
    const remain = Math.max((line.qty_ordered || 0) - (line.qty_received || 0), 0);
    const cur = now.current[line.id] ?? 0;        // not `recv`: another scan may have come in since this one was read
    if (cur >= remain) { flash(`${nameOf(line)} already at max (${remain})`); return; }
    setRecv(now.current = { ...now.current, [line.id]: cur + 1 });
    flash(`+1 ${nameOf(line)}`);
  }

  const outstanding = (po?.lines || []).reduce((n, l) => n + Math.max((l.qty_ordered || 0) - (l.qty_received || 0), 0), 0);
  const qtyFor = (l: Line) => l.serialized ? (serials[l.id] || []).length : (recv[l.id] || 0);
  const toReceive = (po?.lines || []).reduce((n, l) => n + qtyFor(l), 0);
  const received = (po?.status === "received"), canceled = ["cancelled", "canceled"].includes((po?.status || "").toLowerCase());
  const st = (po?.status || "").toLowerCase();
  // Receiving is open once the order is placed and something is still to come: a draft is edited, an order is received.
  const canReceive = canManage && (st === "ordered" || st === "partial") && outstanding > 0;

  const [shipFreight, setShipFreight] = useState("");
  const [recvBin, setRecvBin] = useState<ScannedBin | null>(null);   // ii144c: put this delivery away into a bin
  const [lineBin, setLineBin] = useState<Record<string, string>>({});   // a line going into a bin of its own
  const binsOn = useBinsEnabled();
  const bins = useLocationBins((po as any)?.location_id, binsOn && canReceive);
  async function receive(all = false) {
    if (!po) return;
    setErr(null);
    if (!all && missed.length) { fail("Some scans weren't added. Try them again or clear them first."); return; }
    const remainOf = (l: Line) => Math.max((l.qty_ordered || 0) - (l.qty_received || 0), 0);
    if (all) {
      const short = po.lines.find((l) => l.serialized && remainOf(l) > 0 && (serials[l.id] || []).length < remainOf(l));
      if (short) { fail(`Scan a serial for each unit of ${short.part || prodName(short.part_id)} first (${(serials[short.id] || []).length} of ${remainOf(short)})`); return; }
    }
    if (po.lines.some((l) => l.serialized && (serState[l.id]?.blocked || serState[l.id]?.checking))) { fail("Fix the serials marked in red first"); return; }
    const source = po.lines
      .map((l) => l.serialized
        ? { po_line_id: l.id, qty: (serials[l.id] || []).length, serials: serials[l.id] || [] }
        : { po_line_id: l.id, qty: all ? remainOf(l) : (recv[l.id] || 0) })
      .filter((l) => l.qty > 0)
      .map((l) => (lineBin[l.po_line_id] ? { ...l, bin_id: lineBin[l.po_line_id] } : l));
    if (source.length === 0) { fail("Nothing to receive. Set a quantity first."); return; }
    setBusy(true);
    try {
      const body: any = { lines: source, ...(recvBin ? { bin_id: recvBin.id } : {}) };
      const sf = Number(shipFreight);
      if (sf > 0) { body.shipment_freight = sf; body.shipment_freight_to_cost = true; }  // 144ar
      else if (po.approval?.freight) body.shipment_freight = 0;      // taken out again on purpose
      const r = await api.postOnce<any>(`/inventory/po/${po.id}/receive`, body, recvKey.current);
      recvKey.current = idempotencyKey();
      flash(r.status === "received" ? "Fully received. Stock posted." : "Part received. Stock posted.");
      setShipFreight(""); onChanged(); load(true);
    } catch (e: any) {
      if (maybeSaved(e)) {          // an earlier try, its reply lost, may have brought some of it in
        recvKey.current = idempotencyKey();
        fail("This delivery may already be received. Check the Received column, then receive only what is missing."); load();
      } else {
        fail(e.message || "Couldn't receive this delivery. Try again.");
        if (e?.status === 403) load();      // sent for approval: show that, with what was typed still here
      }
    } finally { setBusy(false); }
  }

  async function setStatus(status: string) {
    if (!po) return;
    setMenu(""); setErr(null); setBusy(true);
    try {
      const r = await api.post<any>(`/inventory/po/${po.id}/status`, { status });
      flash(r.status === "ordered" ? "Ordered. Receive it here when it arrives." : `${humanize(r.status)}.`); onChanged(); load();
    } catch (e: any) { fail(e.message || "Couldn't change status"); } finally { setBusy(false); }
  }

  /** A delivery that takes a placed order over the limit: whoever asked can receive it then. */
  async function approveReceipt() {
    if (!po) return;
    setBusy(true); setErr(null);
    try {
      await api.post(`/inventory/po/${po.id}/approve`, {});
      flash(po.approval?.delivery === false ? "Approved. The order can be sent now." : "Approved. The goods can be received now."); onChanged(); load();
    } catch (e: any) { fail(e.message || "Couldn't approve this"); } finally { setBusy(false); }
  }

  // H-37 — decline a PO that was parked over the spend-approval limit; it stays a draft.
  async function rejectPo() {
    if (!po) return;
    setBusy(true);
    try {
      await api.post(`/inventory/po/${po.id}/reject`, {});
      flash(st === "draft" ? "Declined. The order is a draft again." : "Declined. The order stays as it was placed."); onChanged(); load();
    } catch (e: any) { fail(e.message || "Couldn't decline this"); } finally { setBusy(false); }
  }

  // 144an — manual, configurable workflow stage (Orderry parity). Independent of receipt state.
  async function setWorkflow(key: string) {
    if (!po) return;
    setMenu(""); setErr(null); setBusy(true);
    try {
      await api.post(`/inventory/po/${po.id}/workflow`, { workflow_status: key });
      onChanged(); load();
    } catch (e: any) { fail(e.message || "Couldn't change status"); } finally { setBusy(false); }
  }

  const [freight, setFreight] = useState("");
  async function addFreightRecost() {
    if (!po) return;
    const amt = Number(freight);
    if (!amt) { fail("Enter a freight amount"); return; }
    setErr(null);
    setBusy(true);
    try {
      const existing = (po.charges || []).filter((c) => (c.label || "").toLowerCase() !== "freight");
      const r = await api.post<any>(`/inventory/po/${po.id}/recost`, {
        charges: [...existing, { label: "Freight", amount: amt }], charges_to_cost: true,
      });
      flash(r.applied ? `Stock recosted. ${money(r.applied)} freight added to inventory.` : "Saved. No stock on hand to recost.");
      setFreight(""); onChanged(); load();
    } catch (e: any) { fail(e.message || "Couldn't recost"); } finally { setBusy(false); }
  }

  async function saveInvoice() {
    if (!po) return;
    setBusy(true);
    try {
      await api.post(`/inventory/po/${po.id}/invoice`, { supplier_invoice_total: inv === "" ? null : Number(inv) });
      flash("Supplier invoice saved"); load();
    } catch (e: any) { fail(e.message || "Couldn't save invoice"); } finally { setBusy(false); }
  }

  async function attachInvoice(file: File) {
    if (!po) return;
    setBusy(true);
    try {
      const dataUrl = await fileForUpload(file);   // the shared 10 MB limit (PERF-22)
      await api.post(`/inventory/po/${po.id}/invoice`, { invoice_file: dataUrl, invoice_name: file.name });
      flash("Invoice attached"); load();
    } catch (e: any) { fail(e.message || "Couldn't attach"); } finally { setBusy(false); }
  }

  async function cancelPo() {
    if (!po || !(await confirmDialog("Nothing more can be received on it. This can't be undone.", { title: `Cancel ${po.po_number}?`, danger: true, confirmLabel: "Cancel PO", cancelLabel: "Keep it" }))) return;
    setBusy(true);
    try {
      await api.post(`/inventory/po/${po.id}/cancel`, {});
      flash("Purchase order canceled."); onChanged(); load();
    } catch (e: any) { fail(e.message || "Couldn't cancel"); } finally { setBusy(false); }
  }

  const TONE: Record<string, BadgeTone> = { received: "success", partial: "warning", ordered: "info" };
  const WORD: Record<string, string> = { draft: "Draft", ordered: "Ordered", partial: "Part received", received: "Received", cancelled: "Canceled", canceled: "Canceled", grouped: "Merged" };
  const stage = pipeline.find((s) => s.key === po?.workflow_status);
  const anyRecvd = (po?.lines || []).some((l) => (l.qty_received || 0) > 0);
  const coming = (po?.lines || []).reduce((n, l) => n + Math.max((l.qty_ordered || 0) - (l.qty_received || 0), 0) * (l.unit_cost || 0), 0);
  const menuRow = "flex min-h-[34px] w-full items-center gap-2 rounded-md px-2.5 py-1 text-left text-sm font-medium text-ink-primary outline-none hover:bg-slate-50 focus:bg-slate-50 max-sm:min-h-[44px]";
  const open = po && !received && !canceled && st !== "grouped";
  const needsOk = st === "draft" && po?.approval?.needs;
  const waits = (st === "ordered" || st === "partial") && !!po?.approval?.pending;      // asked while receiving
  const amount = canCost && po ? `${money(po.total || 0)}, over the ${money(po.approval?.limit || 0)} approval limit` : "over the approval limit";

  const footer = po && (<>
    {/* A refusal sits above the buttons, so it is never hidden behind them. */}
    {err && <div className="-mb-2 w-full"><Said err={err} /></div>}
    {editing ? <>
      <ControlButton variant="main" onClick={saveEdit} busy={busy}>{busy ? "Saving…" : "Save changes"}</ControlButton>
      <ControlButton onClick={() => { setEditing(false); setEd(null); setErr(null); }}>Cancel</ControlButton>
    </> : <>
      {canReceive && <>
        <ControlButton variant="main" onClick={() => receive(false)} busy={busy} disabled={toReceive === 0}>{busy ? "Receiving…" : `Receive ${toReceive || ""}`.trim()}</ControlButton>
        {toReceive < outstanding && <ControlButton onClick={() => receive(true)} disabled={busy}>Receive all</ControlButton>}
      </>}
      {waits && po.approval?.can_approve && <>
        <ControlButton onClick={approveReceipt} disabled={busy}>Approve</ControlButton>
        <ControlButton onClick={rejectPo} disabled={busy}>Decline</ControlButton>
      </>}
      {canManage && needsOk && po.approval?.can_approve && <>
        <ControlButton variant="main" onClick={() => setStatus("ordered")} busy={busy}>Approve and order</ControlButton>
        {po.approval.pending && <ControlButton onClick={rejectPo} disabled={busy}>Decline</ControlButton>}
      </>}
      {canManage && st === "draft" && !needsOk && <ControlButton variant="main" onClick={() => setStatus("ordered")} busy={busy}>Mark as ordered</ControlButton>}
      <ControlButton onClick={onClose}>Close</ControlButton>
      {canReceive && <span className="ml-auto text-label text-ink-tertiary">{toReceive} of {outstanding} still to come</span>}
    </>}
  </>);

  return (
    <SheetDrawer label={po?.po_number ? `Purchase order ${po.po_number}` : "Purchase order"} onClose={onClose} footer={footer || undefined}
      title={<span className="flex flex-wrap items-center gap-2">{po?.po_number || "Purchase order"}{po && <Badge tone={canceled ? "danger" : TONE[st] || "neutral"}>{WORD[st] || humanize(po.status)}</Badge>}</span>}
      sub={po?.supplier?.name}>
      {loadErr && !po ? <LoadFailed what="this purchase order" onRetry={() => load(true)} /> : !po ? <p role="status" className="text-sm text-ink-tertiary">Loading…</p> : editing && ed ? (<>
        <div className="grid grid-cols-2 gap-x-5 gap-y-4 max-sm:grid-cols-1">
          <label className="block"><span className={LABEL}>Supplier invoice number</span>
            <input value={ed.supplier_invoice_no} onChange={(e) => edSet({ supplier_invoice_no: e.target.value })} className={INPUT} /></label>
          <div><span className={LABEL}>Invoice date</span><DateField value={ed.supplier_invoice_date} onChange={(v) => edSet({ supplier_invoice_date: v })} /></div>
          <div><span className={LABEL}>Expected</span><DateField value={ed.expected_at} onChange={(v) => edSet({ expected_at: v })} /></div>
          <label className="flex items-center gap-2 self-end text-sm text-ink-primary sm:h-[34px]"><input type="checkbox" checked={ed.on_credit} onChange={(e) => edSet({ on_credit: e.target.checked })} />On credit (adds to the supplier's balance)</label>
        </div>

        <section aria-label="Products" className="border-t border-hairline pt-5">
          <h3 className="mb-1 text-base font-semibold text-ink-primary">Products</h3>
          <Lines stack>
            <thead><tr className={HEAD}><th>Product</th><th className="w-24 text-right">Qty</th><th className="w-28 text-right">Unit cost</th><th className="w-10"><span className="sr-only">Remove</span></th></tr></thead>
            <tbody className={BODY}>
              {ed.lines.map((l: any, i: number) => (
                <tr key={i}>
                  <td>
                    {(l.qty_received || 0) > 0 ? (
                      <span className="font-medium text-ink-primary">{nameOf(l)} <span className="text-xs font-normal text-ink-tertiary">{l.qty_received} received, so it stays</span></span>
                    ) : (
                      <ProductSelect pool={pool} label={`Product, line ${i + 1}`} value={l.part_id} name={l.part_id ? nameOf(l) : undefined} className={INPUT}
                        onPick={(id) => edLine(i, { part_id: id, part: undefined, unit_cost: !l.part_id && l.unit_cost !== "" ? l.unit_cost : knownCost(pool.get(id)) })} />
                    )}
                  </td>
                  <td data-label="Qty"><input type="number" aria-label={`Quantity, line ${i + 1}`} min={0} value={l.qty_ordered} onChange={(e) => edLine(i, { qty_ordered: e.target.value })} className={`${INPUT} text-right tabular-nums`} /></td>
                  <td data-label="Unit cost" className="text-right">{(canCost || !l.id)
                    /* A role that can't see prices still types the cost of a NEW line; an existing line's stays hidden. */
                    ? <input type="number" aria-label={`Unit cost, line ${i + 1}`} min={0} value={l.unit_cost ?? ""} disabled={(l.qty_received || 0) > 0} placeholder="avg" title="Leave blank to use the product's average cost on receipt; type 0 for a free line" onChange={(e) => { const v = e.target.value; edLine(i, { unit_cost: v === "" ? "" : Math.max(0, Number(v) || 0) }); }} className={`${INPUT} text-right tabular-nums`} />
                    : <span className="text-ink-tertiary" title="Your role doesn't see prices">—</span>}</td>
                  <td>{(l.qty_received || 0) === 0 && <button type="button" aria-label="Remove line" onClick={() => edDelLine(i)} className="hit44 grid h-8 w-8 place-items-center rounded-md text-ink-tertiary hover:bg-rose-50 hover:text-rose-600"><M n="close" c="text-base" /></button>}</td>
                </tr>
              ))}
            </tbody>
          </Lines>
          <div className="mt-2 flex items-center gap-5">
            <button type="button" onClick={edAddLine} className={TEXT_BTN}>+ Add line</button>
            <button type="button" onClick={() => setPasting((v) => !v)} className={TEXT_BTN}>Paste from Excel</button>
          </div>
        </section>
        {pasting && <PasteImport onAdd={edImport} onClose={() => setPasting(false)} canCreate={can("can_create_products")} />}

        {canCost && (
          <section aria-label="Charges" className="space-y-3 border-t border-hairline pt-5">
            <h3 className="text-base font-semibold text-ink-primary">Shipping and other charges</h3>
            {(ed.charges || []).map((c: any, i: number) => (
              <div key={i} className="flex items-center gap-2.5">
                <input value={c.label} aria-label={`Charge ${i + 1}`} onChange={(e) => edCharge(i, { label: e.target.value })} placeholder="Label" className={`${INPUT} flex-1`} />
                <input type="number" min={0} aria-label={`Amount of charge ${i + 1}`} value={c.amount} onChange={(e) => edCharge(i, { amount: Number(e.target.value) || 0 })} className="glass-input w-28 text-right tabular-nums" />
                <button type="button" aria-label="Remove charge" onClick={() => edDelCharge(i)} className="hit44 grid h-8 w-8 place-items-center rounded-md text-ink-tertiary hover:bg-rose-50 hover:text-rose-600"><M n="close" c="text-base" /></button>
              </div>
            ))}
            <button type="button" onClick={edAddCharge} className={TEXT_BTN}>+ Add charge</button>
            <label className="flex items-center gap-2 text-sm text-ink-primary"><input type="checkbox" checked={ed.charges_to_cost} onChange={(e) => edSet({ charges_to_cost: e.target.checked })} />Add these charges to the cost of each product when the order is received</label>
            {ed.charges_to_cost && (
              <label className="flex items-center gap-2.5 text-sm text-ink-secondary">Spread by
                <TeklySelect value={ed.alloc_basis || "value"} onChange={(e) => edSet({ alloc_basis: e.target.value })} className="glass-input w-44">
                  <option value="value">What each line costs</option>
                  <option value="qty">Number of units</option>
                  <option value="weight">Weight</option>
                </TeklySelect>
              </label>
            )}
          </section>
        )}
        <label className="block border-t border-hairline pt-5"><span className={LABEL}>Notes</span>
          <textarea value={ed.notes} onChange={(e) => edSet({ notes: e.target.value })} rows={2} className={INPUT} /></label>
      </>) : (<>
        {/* What you can do with it, then the facts. */}
        <div className="flex flex-wrap items-center gap-2">
          {canManage && po.editable && <ControlButton className="max-sm:h-11" aria-label="Edit PO" onClick={startEdit} disabled={busy}>Edit</ControlButton>}
          {canSend && open && <ControlButton className="max-sm:h-11" data-po-menu="send" aria-label="Send to supplier" aria-haspopup="menu" aria-expanded={menu === "send"} onClick={() => setMenu((m) => (m === "send" ? "" : "send"))} disabled={busy}>Send to supplier<M n="expand_more" c="text-base text-ink-tertiary" /></ControlButton>}
          <ControlButton className="max-sm:h-11" onClick={() => openAuthedDoc(`/print/purchase-order/${poId}`).catch(() => fail("Couldn't open the PDF. Try again."))}>Print or PDF</ControlButton>
          {canManage && po.editable && <ControlButton onClick={cancelPo} disabled={busy} className="max-sm:h-11 !text-rose-700">Cancel order</ControlButton>}
          {menu === "send" && <FloatingMenu anchorSel='[data-po-menu="send"]' onClose={() => setMenu("")} width={180} label="Send to supplier">
            {[["email", "Email"], ["sms", "SMS"], ["whatsapp", "WhatsApp"]].map(([c, l]) => <button key={c} type="button" onClick={() => sendPo(c)} className={menuRow}>{l}</button>)}
          </FloatingMenu>}
        </div>
        {toast && <p role="status" className="rounded-md bg-emerald-50 px-3 py-2 text-sm text-emerald-800">{toast}</p>}
        {needsOk && (
          <p className="rounded-md bg-amber-50 px-3 py-2 text-sm text-amber-800">
            {po.approval?.can_approve ? `This order is ${amount}. Approve it to place the order.`
              : `This order is ${amount}${po.approval?.pending ? ", and has been sent for approval" : ""}. Someone with the “Approve purchase orders” permission has to approve it first.`}
          </p>
        )}
        {waits && po.approval?.delivery === false && (
          <p className="rounded-md bg-amber-50 px-3 py-2 text-sm text-amber-800">
            {`This order is ${amount}. `}
            {po.approval.can_approve ? "Approve it so it can be sent to the supplier." : "It can be sent to the supplier once it is approved."}
          </p>
        )}
        {waits && po.approval?.delivery !== false && (
          <p className="rounded-md bg-amber-50 px-3 py-2 text-sm text-amber-800">
            {canCost && po.approval?.on_receipt ? `What arrived takes this order to ${money(po.approval.on_receipt)}, over the ${money(po.approval.limit || 0)} approval limit.` : "What arrived takes this order over the approval limit."}{" "}
            {po.approval?.can_approve ? (canReceive ? "Approve it, or receive the goods yourself." : "Approve it so the goods can be received.") : "It has been sent for approval."}
          </p>
        )}
        <Facts>
          <Fact label="Expected" first>{po.expected_at ? fmtDay(po.expected_at) : "No date"}</Fact>
          <Fact label="Ordered">{po.ordered_at ? d(po.ordered_at) : "Not yet"}</Fact>
          <Fact label={received ? "Received" : "Still to come"}>{received ? d(po.received_at) : `${outstanding} unit${outstanding === 1 ? "" : "s"}${canCost && coming > 0 ? `, ${money(coming)}` : ""}`}</Fact>
          <Fact label="Terms" first>{po.on_credit ? "On credit" : "Paid now"}</Fact>
          <Fact label="Supplier invoice">{[po.supplier_invoice_no, d(po.supplier_invoice_date)].filter(Boolean).join(", ") || "None yet"}</Fact>
          <Fact label="Stage">{canManage && !canceled && pipeline.length > 0
            ? <button type="button" data-po-menu="stage" aria-label="Change stage" aria-haspopup="menu" aria-expanded={menu === "stage"} disabled={busy} onClick={() => setMenu((m) => (m === "stage" ? "" : "stage"))} className="hit44 inline-flex items-center gap-1.5 rounded hover:text-primary">
                {stage && <span className="h-2 w-2 rounded-full" style={{ backgroundColor: stage.color }} />}{stage?.name || "None"}<M n="expand_more" c="text-base text-ink-tertiary" /></button>
            : <>{stage && <span className="h-2 w-2 rounded-full" style={{ backgroundColor: stage.color }} />}{stage?.name || "None"}</>}</Fact>
        </Facts>
        {menu === "stage" && <FloatingMenu anchorSel='[data-po-menu="stage"]' align="end" onClose={() => setMenu("")} width={220} label="Stage">
          {pipeline.map((x) => (
            <button key={x.key} type="button" onClick={() => setWorkflow(x.key)} className={menuRow}><span className="h-2 w-2 rounded-full" style={{ backgroundColor: x.color }} />{x.name}{x.key === po.workflow_status && <M n="check" c="ml-auto text-base text-primary" />}</button>
          ))}
        </FloatingMenu>}

        <section aria-label="Products" className="border-t border-hairline pt-5">
          <div className="mb-1 flex flex-wrap items-center gap-3">
            <h3 className="mr-auto text-base font-semibold text-ink-primary">Products</h3>
            {canReceive && <input value={scan} aria-label="Scan to receive" onChange={(e) => setScan(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter") onScan(scan); }}
              placeholder="Scan or type a barcode to add 1" className="glass-input w-64 max-sm:w-full" />}
          </div>
          {canReceive && missed.length > 0 && <div className="my-3"><MissedScans list={missed} what="wasn't added" onClear={clearMissed}
            onRetry={(id) => { const x = missed.find((m) => m.id === id); clearMissed(id); if (x) onScan(x.code); }} /></div>}
          {canReceive && binsOn && (
            <div className="my-3"><span className={LABEL}>Put away into a bin (optional, otherwise the location's default bin)</span>
              <BinScanField label="Into" current={recvBin} locationId={(po as any)?.location_id} onBin={setRecvBin} onClear={() => setRecvBin(null)} /></div>
          )}
          <Lines stack>
            <thead><tr className={HEAD}><th>Product</th><th className="text-right">Ordered</th><th className="text-right">Received</th>{canCost && <th className="text-right">Unit cost</th>}{canReceive && <th className="w-28 text-right">Receive now</th>}</tr></thead>
            <tbody className={BODY}>
              {po.lines.map((l) => {
                const remain = Math.max((l.qty_ordered || 0) - (l.qty_received || 0), 0);
                const scanRow = canReceive && l.serialized && remain > 0;
                return (<Fragment key={l.id}>
                  <tr className={scanRow ? "border-b-0" : undefined}>
                    <td><span className="font-medium text-ink-primary">{nameOf(l)}</span>{l.serialized && <span className="block text-xs text-ink-tertiary">Serial-tracked</span>}
                      {canReceive && remain > 0 && bins.length > 0 && (
                        <div className="mt-1.5 flex items-center gap-2 text-label max-sm:flex-col max-sm:items-stretch max-sm:gap-1">
                          <label htmlFor={`po-bin-${l.id}`} className="shrink-0 text-ink-secondary">Into bin</label>
                          <div className="min-w-[96px] max-w-[190px] flex-1"><BinSelect id={`po-bin-${l.id}`} aria-label={`Bin for ${l.part || "this line"}`} bins={bins} value={lineBin[l.id] || ""}
                            onChange={(v) => setLineBin((m) => ({ ...m, [l.id]: v }))} auto={recvBin ? `${recvBin.name} (as above)` : undefined} /></div>
                        </div>
                      )}</td>
                    <td data-label="Ordered" className="text-right tabular-nums">{l.qty_ordered}</td>
                    <td data-label="Received" className="text-right tabular-nums">{l.qty_received || 0}{remain > 0 && (l.qty_received || 0) > 0 && <span className="text-xs text-amber-800"> ({remain} left)</span>}</td>
                    {canCost && <td data-label="Unit cost" className="text-right tabular-nums">{l.unit_cost == null ? <span className="text-ink-tertiary" title="No cost set: the average cost is used on receipt">avg</span> : money(l.unit_cost)}</td>}
                    {canReceive && <td data-label="Receive now" className="text-right">
                      {l.serialized
                        ? <span className="font-medium tabular-nums text-ink-primary" title="One per scanned serial">{(serials[l.id] || []).length}</span>
                        : <input type="number" min={0} max={remain} value={recv[l.id] ?? 0}
                            onChange={(e) => { setErr(null); setRecv({ ...recv, [l.id]: Math.max(0, Math.min(remain, Number(e.target.value) || 0)) }); }}
                            disabled={remain === 0} aria-label={`Receive now: ${l.part || "line"}`}
                            className="glass-input w-20 text-right tabular-nums disabled:opacity-40 max-sm:w-full" />}
                    </td>}
                  </tr>
                  {scanRow && (
                    <tr><td colSpan={5}>
                      <SerialEntry value={serials[l.id] || []} target={remain} partId={l.part_id}
                        others={Object.entries(serials).flatMap(([id, v]) => id !== l.id ? v : [])}
                        onChange={(v) => { setErr(null); setSerials((m) => ({ ...m, [l.id]: v })); }}
                        onState={(st2) => setSerState((m) => ({ ...m, [l.id]: { blocked: st2.blocked, checking: st2.checking } }))} />
                    </td></tr>
                  )}
                </Fragment>);
              })}
            </tbody>
          </Lines>
          {canCost && (
            <dl className="ml-auto mt-3 w-full max-w-[280px] space-y-1.5 text-sm">
              <div className="flex justify-between text-ink-secondary"><dt>Subtotal</dt><dd className="tabular-nums">{money(po.subtotal)}</dd></div>
              {(po.charges || []).map((c, i) => <div key={i} className="flex justify-between text-ink-secondary"><dt>{c.label}</dt><dd className="tabular-nums">{money(c.amount)}</dd></div>)}
              <div className="flex justify-between border-t border-hairline pt-1.5 font-medium text-ink-primary"><dt>Total</dt><dd className="tabular-nums">{money(po.total)}</dd></div>
              {po.charges_to_cost && (po.charges_total || 0) > 0 && <p className="text-xs text-ink-tertiary">The charges are part of each product's cost.</p>}
            </dl>
          )}
          {canReceive && canCost && (
            <label className="mt-4 flex flex-wrap items-center gap-2.5 text-sm text-ink-secondary" title="Shipping billed with this delivery is added to the cost of the products received now">Shipping on this delivery
              <input type="number" min={0} value={shipFreight} onChange={(e) => setShipFreight(e.target.value)} placeholder="0.00" className="glass-input w-28 text-right tabular-nums" />
              {!!po.approval?.freight && Number(shipFreight) === po.approval.freight && <span className="text-xs text-ink-tertiary">From the request</span>}</label>
          )}
        </section>

        {canManage && canCost && anyRecvd && (
          <SheetSection title="Shipping bill came later">
            <div className="flex items-end gap-2.5">
              <label className="block w-44"><span className={LABEL}>Shipping or customs</span>
                <input type="number" min={0} value={freight} onChange={(e) => setFreight(e.target.value)} placeholder="0.00" className={`${INPUT} text-right tabular-nums`} /></label>
              <ControlButton onClick={addFreightRecost} disabled={busy || !freight}>Add to product cost</ControlButton>
            </div>
            <p className="mt-2 text-label text-ink-tertiary">It is shared out over what this order has brought in, and the value of your stock changes straight away.</p>
          </SheetSection>
        )}

        {/* ordered vs received vs billed: all money, so only for a role that sees prices */}
        {canCost && po.match && po.match.status !== "pending" && (
          <SheetSection title="Supplier's invoice">
            <p className={`mb-4 text-sm ${po.match.status === "variance" ? "text-rose-600" : po.match.status === "matched" ? "text-emerald-700" : "text-ink-secondary"}`}>
              {po.match.price_variance ? `Billed ${money(po.match.invoiced_total || 0)}: ${money(Math.abs(po.match.price_variance))} ${po.match.price_variance > 0 ? "more" : "less"} than what arrived should cost (${money(po.match.expected_cost)}).`
                : po.match.status === "matched" ? "The order, what arrived and the invoice all agree."
                  : po.match.status === "variance" ? `${po.match.received_qty} of ${po.match.ordered_qty} ordered have arrived.`
                    : `What arrived should cost ${money(po.match.expected_cost)}. Type what they billed to check it.`}</p>
            <div className="flex flex-wrap items-end gap-2.5">
              <label className="block w-44"><span className={LABEL}>Invoice total</span>
                <input type="number" min={0} value={inv} disabled={!canManage} onChange={(e) => setInv(e.target.value)} placeholder="What they billed" className={`${INPUT} text-right tabular-nums`} /></label>
              {canManage && <ControlButton onClick={saveInvoice} disabled={busy}>Save</ControlButton>}
              {po.supplier_invoice_file && <ControlButton onClick={() => openAuthedDoc(po.supplier_invoice_file!.url).catch(() => fail("Couldn't open the file. Try again."))} icon={<M n="description" c="text-base" />}><span className="max-w-[180px] truncate">{po.supplier_invoice_file.name || "Invoice file"}</span></ControlButton>}
              {canManage && <label className={`${TEXT_BTN} inline-flex h-[34px] cursor-pointer items-center`}>{po.supplier_invoice_file ? "Replace file" : "Attach a file"}
                <input type="file" accept="application/pdf,image/*" className="sr-only" onChange={(e) => { const f = e.target.files?.[0]; if (f) attachInvoice(f); e.target.value = ""; }} /></label>}
            </div>
          </SheetSection>
        )}

        {receipts.length > 0 && (
          <SheetSection title="Received so far">
            <ul className="divide-y divide-[rgb(var(--c-hairline))]">
              {receipts.map((r) => (
                <li key={r.id} className="flex items-center gap-3 py-2 text-sm">
                  <span className="min-w-0 flex-1"><span className="block truncate text-ink-primary">{r.part}</span><span className="block text-xs text-ink-tertiary">{[d(r.at), r.by].filter(Boolean).join(", ")}</span></span>
                  <span className="tabular-nums text-ink-primary">+{r.qty}</span>
                  {canCost && <span className="w-20 text-right tabular-nums text-ink-secondary">{r.unit_cost == null ? <span title="Its cost wasn't known">—</span> : money(r.unit_cost)}</span>}
                </li>
              ))}
            </ul>
          </SheetSection>
        )}
        {po.notes && <SheetSection title="Notes"><p className="whitespace-pre-wrap text-sm text-ink-primary">{po.notes}</p></SheetSection>}
      </>)}
    </SheetDrawer>
  );
}
