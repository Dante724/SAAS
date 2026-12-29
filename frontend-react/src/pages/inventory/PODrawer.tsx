import { humanize } from "../../lib/humanize";
import TeklySelect from "../../components/TeklySelect";
import { buttonClass } from "../../components/Button";
import Drawer from "../../components/Drawer";
import { Fragment, useEffect, useState } from "react";
import { M } from "../../components/Shell";
import { api, openAuthedDoc } from "../../api/client";
import DateField from "../../components/DateField";
import { Product, money } from "./types";
import { confirmDialog } from "../../lib/dialog";
import { fmtDay, fmtServerTime } from "../../lib/serverTime";
import { loadFailed } from "../../lib/notice";
import SerialEntry from "../../components/SerialEntry";
import PasteImport, { ImportedLine } from "./PasteImport";
import { knownCost } from "./pasteMap";
import { useMe } from "../../context/Me";
import BinScanField, { ScannedBin } from "../../components/BinScanField";
import { BinSelect } from "../../components/BinPicker";
import { useBinsEnabled, useLocationBins } from "../../hooks/useBins";
import { Badge, type BadgeTone } from "../../components/Card";
import { theadRowClass } from "../../components/Table";
import { fileForUpload } from "../../lib/media";

/** PO detail + the missing Receive action. Receiving posts to the ONE real path
 * (`/inventory/po/{id}/receive`) that lands stock, moving-average cost, FIFO layers,
 * landed cost, supplier balance and honours reservations. Before this the whole
 * pipeline was unreachable and POs stayed open forever. */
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
  approval?: { limit: number; over: boolean; needs: boolean; pending: boolean; requested_by?: string | null; can_approve: boolean };
};

// A bare shop date as-is; a timestamp in the viewer's clock. Always "Oct 29, 2026".
const d = (s?: string | null) => (!s ? "" : (s.length <= 10 ? fmtDay(s) : fmtServerTime(s, { month: "short", day: "numeric", year: "numeric" })) || "");

export default function PODrawer({ poId, onClose, onChanged }: { poId: string; onClose: () => void; onChanged: () => void }) {
  const [po, setPo] = useState<PODetail | null>(null);
  const [recv, setRecv] = useState<Record<string, number>>({});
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
  const [pool, setPool] = useState<Product[]>([]);
  const [sendMenu, setSendMenu] = useState(false);
  const [statusMenu, setStatusMenu] = useState(false);
  const [pipeline, setPipeline] = useState<WfStatus[]>([]);   // configurable PO workflow stages
  const [receipts, setReceipts] = useState<{ id: string; part: string; qty: number; unit_cost: number; by?: string | null; at: string }[]>([]);
  const [scan, setScan] = useState("");

  function load() {
    api.get<PODetail>(`/inventory/po/${poId}`).then((p) => {
      setPo(p);
      setInv(p.supplier_invoice_total != null ? String(p.supplier_invoice_total) : "");
      // default each line's receive qty to the outstanding remainder
      setRecv(Object.fromEntries(p.lines.map((l) => [l.id, l.serialized ? 0 : Math.max((l.qty_ordered || 0) - (l.qty_received || 0), 0)])));
      setSerials({}); setSerState({});
    }).catch(() => setToast("Could not load PO"));
    api.get<any>(`/inventory/po/${poId}/receipts`).then((r) => setReceipts(r.items || [])).catch(loadFailed("purchase order receipts"));
  }
  useEffect(load, [poId]);
  useEffect(() => { api.get<any>("/catalog/products").then((r) => setPool(r.items || [])).catch(loadFailed("products")); }, []);
  useEffect(() => { api.get<any>("/statuses?record_type=purchase_order").then((r) => setPipeline(r.items || [])).catch(loadFailed("statuses")); }, []);
  const flash = (m: string) => { setToast(m); setTimeout(() => setToast(null), 2200); };
  // A refusal the user must read and act on: red, persistent, announced to screen readers.
  const fail = (m: string) => { setErr(m); setToast(null); };

  function startEdit() {
    if (!po) return;
    setEd({
      supplier_invoice_no: po.supplier_invoice_no || "", supplier_invoice_date: po.supplier_invoice_date || "",
      expected_at: po.expected_at || "", notes: po.notes || "", on_credit: !!po.on_credit,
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
  const [pasting, setPasting] = useState(false);   // 13b: paste the supplier's sheet into this PO
  function edImport(lines: ImportedLine[]) {
    setPool((xs) => [...xs, ...lines.filter((l) => l.created && !xs.some((x) => x.id === l.part_id)).map((l) => ({ id: l.part_id, name: l.name, cost_price: l.cost } as any))]);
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
    const lines = ed.lines.filter((l: any) => l.part_id && l.qty_ordered > 0)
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
        on_credit: ed.on_credit, charges_to_cost: ed.charges_to_cost, alloc_basis: ed.alloc_basis,
        charges: (ed.charges || []).filter((c: any) => (c.label || "").trim() || c.amount).map((c: any) => ({ label: c.label || "Charge", amount: Number(c.amount) || 0 })),
        lines,
      });
      flash("Saved"); setEditing(false); setEd(null); onChanged(); load();
    } catch (e: any) { fail(e.message || "Couldn't save"); } finally { setBusy(false); }
  }

  async function sendPo(channel: string) {
    if (!po) return;
    setSendMenu(false); setBusy(true);
    try {
      const r = await api.post<any>(`/inventory/po/${po.id}/send`, { channel });
      // H-16: the server refuses when there's no address, so success always means it went out; never
      // claim "Sent" otherwise. (`delivered` is the honest flag; `logged` kept for older servers.)
      if (r.delivered ?? r.logged) flash(`Sent to supplier by ${channel}${r.to ? ` (${r.to})` : ""}`);
      else fail(`Couldn't send by ${channel} — the supplier has no contact details on file.`);
    } catch (e: any) { fail(e.message || "Couldn't send"); } finally { setBusy(false); }
  }

  const prodName = (id: string) => pool.find((p) => p.id === id)?.name || id;

  // barcode receiving: scan a code → match a PO line by the product's sku/barcode/code → +1 to receive
  async function onScan(code: string) {
    const c = code.trim().toLowerCase();
    if (!c || !po) return;
    const p: any = pool.find((x: any) => [x.sku, x.barcode, x.code].some((v: any) => (v || "").toLowerCase() === c));
    let line = p && po.lines.find((l) => l.part_id === p.id);
    if (!line) {
      // the server also knows extra barcodes, UPC / EAN forms and scanner prefixes
      const hit = await api.post<any>("/scan/resolve", { code: code.trim() }).catch(() => null);
      if (hit?.type === "product") line = po.lines.find((l) => l.part_id === hit.id);
      // ii144c: a bin label says where this delivery is being put away
      if (hit?.type === "bin" && (!(po as any).location_id || hit.location_id === (po as any).location_id)) {
        setRecvBin({ id: hit.id, name: hit.label }); flash(`Putting away into bin ${hit.label}`); setScan(""); return;
      }
      if (!line) { flash(`No line on this PO matches "${code}"`); setScan(""); return; }
    }
    if (line.serialized) { flash(`${prodName(line.part_id)} is tracked by serial. Scan each unit's serial in the box under it.`); setScan(""); return; }
    const remain = Math.max((line.qty_ordered || 0) - (line.qty_received || 0), 0);
    const cur = recv[line.id] ?? 0;
    if (cur >= remain) { flash(`${prodName(line.part_id)} already at max (${remain})`); setScan(""); return; }
    setRecv({ ...recv, [line.id]: cur + 1 });
    flash(`+1 ${prodName(line.part_id)}`); setScan("");
  }

  const outstanding = (po?.lines || []).reduce((n, l) => n + Math.max((l.qty_ordered || 0) - (l.qty_received || 0), 0), 0);
  const qtyFor = (l: Line) => l.serialized ? (serials[l.id] || []).length : (recv[l.id] || 0);
  const toReceive = (po?.lines || []).reduce((n, l) => n + qtyFor(l), 0);
  const received = (po?.status === "received");
  const st = (po?.status || "").toLowerCase();
  // Receiving is only open once the PO is placed (Ordered) and while stock is still
  // outstanding — mirrors ShopMonkey/ServiceTitan: a Draft is edited, an Ordered PO is received.
  const canReceive = (st === "ordered" || st === "partial") && outstanding > 0;

  const [shipFreight, setShipFreight] = useState("");
  const [recvBin, setRecvBin] = useState<ScannedBin | null>(null);   // ii144c: put this delivery away into a bin
  const [lineBin, setLineBin] = useState<Record<string, string>>({});   // a line going into a bin of its own
  const binsOn = useBinsEnabled();
  const bins = useLocationBins((po as any)?.location_id, binsOn && canReceive);
  async function receive(all = false) {
    if (!po) return;
    setErr(null);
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
      const r = await api.post<any>(`/inventory/po/${po.id}/receive`, body);
      flash(r.status === "received" ? "Fully received. Stock posted." : "Partially received. Stock posted.");
      setShipFreight(""); onChanged(); load();
    } catch (e: any) { fail(e.message || "Couldn't receive this delivery. Try again."); } finally { setBusy(false); }
  }

  async function setStatus(status: string) {
    if (!po) return;
    setStatusMenu(false); setBusy(true);
    try {
      const r = await api.post<any>(`/inventory/po/${po.id}/status`, { status });
      flash(`Status: ${humanize(r.status)}`); onChanged(); load();
    } catch (e: any) { fail(e.message || "Couldn't change status"); } finally { setBusy(false); }
  }

  // H-37 — decline a PO that was parked over the spend-approval limit; it stays a draft.
  async function rejectPo() {
    if (!po) return;
    setBusy(true);
    try {
      await api.post(`/inventory/po/${po.id}/reject`, {});
      flash("Approval declined — the order is back to draft."); onChanged(); load();
    } catch (e: any) { fail(e.message || "Couldn't decline this"); } finally { setBusy(false); }
  }

  // 144an — manual, configurable workflow stage (Orderry parity). Independent of receipt state.
  async function setWorkflow(key: string) {
    if (!po) return;
    setStatusMenu(false); setBusy(true);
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
    if (!po || !(await confirmDialog(`Cancel ${po.po_number}? This can't be undone.`, { danger: true, confirmLabel: "Cancel PO" }))) return;
    setBusy(true);
    try {
      await api.post(`/inventory/po/${po.id}/cancel`, {});
      flash("Purchase order cancelled"); onChanged(); load();
    } catch (e: any) { fail(e.message || "Couldn't cancel"); } finally { setBusy(false); }
  }

  const MATCH: Record<string, { label: string; tone: BadgeTone; icon: string }> = {
    pending: { label: "Awaiting receipt", tone: "neutral", icon: "schedule" },
    unbilled: { label: "Awaiting invoice", tone: "info", icon: "request_quote" },
    matched: { label: "3-way matched", tone: "success", icon: "verified" },
    variance: { label: "Variance", tone: "danger", icon: "report" },
  };

  const stTone = (s?: string): BadgeTone => s === "received" ? "success"
    : s === "partial" ? "warning"
      : s === "ordered" ? "info"
        : s === "cancelled" || s === "canceled" ? "danger"
          : "neutral";
  const stLabel: Record<string, string> = {
    draft: "Draft", ordered: "Ordered", partial: "Partially received",
    received: "Received", cancelled: "Cancelled", canceled: "Cancelled", grouped: "Grouped",
  };

  return (
    <Drawer label={po?.po_number ? `Purchase order ${po.po_number}` : "Purchase order"} onClose={onClose} size="lg"
      header={<>
        {/* On a phone Close stays beside the number and the other buttons get their own line below. */}
        <div className="px-6 pt-5 pb-3 border-b border-slate-100 flex items-start justify-between max-sm:flex-wrap max-sm:justify-start max-sm:gap-1 max-sm:pr-3">
          <div className="flex items-center gap-2.5 max-sm:flex-1 max-sm:basis-[calc(100%-3rem)]">
            <div>
              <div className="flex flex-wrap items-center gap-2">
                <h2 className="text-base font-semibold text-ink-primary leading-tight font-mono">{po?.po_number || "Purchase order"}</h2>
                {/* 144an — manual, configurable WORKFLOW stage (primary). Set from the pipeline. */}
                {po && (() => {
                  const wf = pipeline.find((s) => s.key === po.workflow_status);
                  const editable2 = !editing && st !== "cancelled" && st !== "canceled";
                  return (
                    <div className="relative">
                      <button onClick={() => { if (editable2) setStatusMenu((v) => !v); }} disabled={busy}
                        className={`hit44 inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-xs font-semibold border ${editable2 ? "hover:brightness-95" : "cursor-default"}`}
                        style={wf ? { backgroundColor: wf.color + "22", color: wf.color, borderColor: wf.color + "55" } : undefined}>
                        {wf?.name || po.workflow_status || "Draft"}
                        {editable2 && <M n="expand_more" c="text-xs" />}
                      </button>
                      {statusMenu && (
                        <div className="absolute left-0 top-8 z-20 w-52 max-h-72 overflow-y-auto bg-raised rounded-xl shadow-clay-card border border-slate-200/80 py-1 text-xs">
                          <div className="px-3 py-1.5 text-xs font-semibold text-ink-tertiary">Set status</div>
                          {pipeline.map((s) => (
                            <button key={s.key} onClick={() => setWorkflow(s.key)}
                              className={`w-full text-left px-3 py-2 hover:bg-slate-100 font-semibold flex items-center gap-2 ${s.key === po.workflow_status ? "text-ink-primary" : "text-ink-secondary"}`}>
                              <span className="w-2 h-2 rounded-full shrink-0" style={{ backgroundColor: s.color }} />{s.name}
                              {s.key === po.workflow_status && <M n="check" c="text-sm text-primary ml-auto" />}
                            </button>
                          ))}
                          {pipeline.length === 0 && <div className="px-3 py-2 text-ink-tertiary">Configure stages in Settings → Statuses → Purchase orders.</div>}
                        </div>
                      )}
                    </div>
                  );
                })()}
                {/* Receipt state (auto, read-only) — never hand-set; driven by actual receiving. */}
                {po && st !== "draft" && (
                  <span title="Receipt state. Updates as you receive stock."><Badge tone={stTone(st)} size="sm" className="gap-1">
                    <M n={st === "received" ? "check_circle" : "local_shipping"} c="text-xs" />{stLabel[st] || po.status}</Badge></span>
                )}
                {po?.match && MATCH[po.match.status] && (
                  <Badge tone={MATCH[po.match.status].tone} size="sm" className="gap-1">
                    <M n={MATCH[po.match.status].icon} c="text-xs" />{MATCH[po.match.status].label}</Badge>
                )}
              </div>
              <span className="text-xs text-ink-tertiary">{[po?.supplier?.name, po?.ordered_at && `ordered ${d(po.ordered_at)}`, po?.expected_at && `expected ${d(po.expected_at)}`].filter(Boolean).join(" · ")}</span>
            </div>
          </div>
          <div className="flex items-center gap-1 max-sm:contents">
            {po?.editable && !editing && <button aria-label="Edit PO" onClick={startEdit} disabled={busy} title="Edit PO" className="w-8 h-8 max-sm:order-1 max-sm:w-11 max-sm:h-11 rounded-lg grid place-items-center text-ink-tertiary hover:text-primary hover:bg-slate-100"><M n="edit" c="text-base" /></button>}
            {po && !received && po.status !== "cancelled" && !editing && (
              <div className="relative max-sm:order-1">
                <button aria-label="Send to supplier" onClick={() => setSendMenu((v) => !v)} disabled={busy} title="Send to supplier" className="w-8 h-8 max-sm:w-11 max-sm:h-11 rounded-lg grid place-items-center text-ink-tertiary hover:text-primary hover:bg-slate-100"><M n="send" c="text-base" /></button>
                {sendMenu && (
                  <div className="absolute right-0 top-9 max-sm:right-auto max-sm:left-0 max-sm:top-11 z-10 w-40 bg-raised rounded-xl shadow-clay-card border border-slate-200/80 py-1 text-xs">
                    {[["email", "Email"], ["sms", "SMS"], ["whatsapp", "WhatsApp"]].map(([c, l]) => (
                      <button key={c} onClick={() => sendPo(c)} className="w-full text-left px-3 py-2 hover:bg-slate-100 text-ink-secondary font-semibold">{l}</button>
                    ))}
                  </div>
                )}
              </div>
            )}
            {po?.editable && !editing && <button aria-label="Cancel PO" onClick={cancelPo} disabled={busy} title="Cancel PO" className="w-8 h-8 max-sm:order-1 max-sm:w-11 max-sm:h-11 rounded-lg grid place-items-center text-ink-tertiary hover:text-rose-600 hover:bg-rose-50"><M n="cancel" c="text-base" /></button>}
            <button aria-label="Print / PDF" onClick={() => openAuthedDoc(`/print/purchase-order/${poId}`).catch(() => flash("Could not open PDF"))} title="Print / PDF" className="w-8 h-8 max-sm:order-1 max-sm:w-11 max-sm:h-11 rounded-lg grid place-items-center text-ink-tertiary hover:text-primary hover:bg-slate-100"><M n="print" c="text-base" /></button>
            <button aria-label="Close" onClick={onClose} className="w-8 h-8 max-sm:w-11 max-sm:h-11 rounded-full grid place-items-center text-ink-tertiary hover:text-ink-primary hover:bg-slate-100"><M n="close" c="text-lg" /></button>
          </div>
        </div>
      </>}
      footer={po && (editing || canReceive || received || st === "cancelled" || st === "canceled" || err) ? <>
        {/* A refusal sits here, above the buttons, in full width so it wraps to as many lines as it
            needs and is never hidden behind the footer the way the old foot-of-drawer toast was. */}
        {err && <div role="alert" className="w-full flex items-start gap-1.5 rounded-xl border border-rose-200 bg-rose-50 px-3 py-2 text-xs font-semibold text-rose-700">
          <M n="error" c="text-sm mt-px shrink-0" /><span className="min-w-0">{err}</span>
        </div>}
        {/* edit action bar */}
        {editing && (<>
            <button onClick={saveEdit} disabled={busy} className={buttonClass("primary", "md")}><M n="check" c="text-sm" />{busy ? "Saving…" : "Save changes"}</button>
            <button onClick={() => { setEditing(false); setEd(null); }} className="hit44 h-9 px-3.5 rounded-xl border border-slate-200 bg-white text-ink-primary text-xs font-semibold hover:bg-slate-50">Cancel</button>
        </>)}
        {/* receive action bar */}
        {canReceive && !editing && (<>
            <div className="flex items-center gap-2">
              <button onClick={() => receive(false)} disabled={busy || toReceive === 0}
                className="hit44 h-9 px-3.5 rounded-xl bg-primary text-white text-xs font-semibold hover:bg-primary-container disabled:opacity-50 flex items-center gap-1.5">
                <M n="inventory" c="text-sm" />{busy ? "Receiving…" : `Receive ${toReceive || ""}`.trim()}
              </button>
              <button onClick={() => receive(true)} disabled={busy}
                className="hit44 h-9 px-3.5 rounded-xl border border-slate-200 bg-white text-ink-primary text-xs font-semibold hover:bg-slate-50 disabled:opacity-50 flex items-center gap-1.5">
                <M n="done_all" c="text-sm" />Receive all
              </button>
            </div>
            <div className="ml-auto flex items-center gap-3">
              <span className="text-xs text-ink-tertiary">{outstanding} outstanding · receiving {toReceive}</span>
              {/* 144ar — freight billed with THIS delivery, capitalised into these units' cost */}
              <label className="flex items-center gap-2 text-xs text-ink-secondary" title="Shipping billed with this delivery is added to the cost of the products received now">
                <span className="flex items-center gap-1"><M n="local_shipping" c="text-sm text-ink-tertiary" />Shipping on this delivery</span>
                <input type="number" min={0} value={shipFreight} onChange={(e) => setShipFreight(e.target.value)}
                  placeholder="0.00" className="glass-input h-9 rounded-xl px-3 w-28 text-right tabular-nums text-xs" />
              </label>
            </div>
        </>)}
        {po && received && <div className="text-xs text-emerald-700 font-semibold flex items-center gap-1.5"><M n="check_circle" c="text-sm" />Fully received {d(po.received_at)}. Stock added to inventory.</div>}
        {po && (st === "cancelled" || st === "canceled") && <div className="text-xs text-rose-600 font-semibold flex items-center gap-1.5"><M n="cancel" c="text-sm" />This purchase order was cancelled.</div>}
      </> : undefined}>
          {!po ? <div className="text-sm text-ink-tertiary">Loading…</div> : editing && ed ? (
            /* ── EDIT MODE (PATCH /po) ── */
            <div className="space-y-4">
              <div className="grid grid-cols-2 gap-3 text-xs">
                <div><label className="block text-xs font-semibold text-ink-tertiary mb-1">Supplier invoice #</label>
                  <input value={ed.supplier_invoice_no} onChange={(e) => edSet({ supplier_invoice_no: e.target.value })} className="glass-input h-9 rounded-xl px-3 w-full" /></div>
                <div><label className="block text-xs font-semibold text-ink-tertiary mb-1">Invoice date</label>
                  <DateField value={ed.supplier_invoice_date} onChange={(v) => edSet({ supplier_invoice_date: v })} /></div>
                <div><label className="block text-xs font-semibold text-ink-tertiary mb-1">Expected</label>
                  <DateField value={ed.expected_at} onChange={(v) => edSet({ expected_at: v })} /></div>
                <label className="flex items-end gap-2 pb-2 text-ink-secondary cursor-pointer"><input type="checkbox" checked={ed.on_credit} onChange={(e) => edSet({ on_credit: e.target.checked })} />On credit</label>
              </div>

              {/* editable lines */}
              <div className="rounded-2xl border border-slate-200/80 overflow-hidden">
                <table className="stack-lines w-full text-left text-xs">
                  <thead>
                    <tr className={theadRowClass}><th className="py-2 px-3">Product</th><th className="py-2 px-2 text-right w-20">Qty</th><th className="py-2 px-2 text-right w-24">Unit cost</th><th className="w-8" /></tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {ed.lines.map((l: any, i: number) => (
                      <tr key={i}>
                        <td className="py-2 px-3">
                          {(l.qty_received || 0) > 0 ? (
                            <span className="font-semibold text-ink-primary">{prodName(l.part_id)} <span className="text-xs text-ink-tertiary">· {l.qty_received} received, locked</span></span>
                          ) : (
                            <TeklySelect value={l.part_id} onChange={(e) => { const p: any = pool.find((x) => x.id === e.target.value); edLine(i, { part_id: e.target.value, unit_cost: knownCost(p) }); }} className="glass-input h-9 rounded-xl px-3 w-full">
                              <option value="">Select product…</option>{pool.map((p) => <option key={p.id} value={p.id}>{p.name}{p.sku ? ` · ${p.sku}` : ""}</option>)}
                            </TeklySelect>
                          )}
                        </td>
                        <td data-label="Qty" className="py-2 px-2"><input type="number" aria-label={`Quantity, line ${i + 1}`} min={0} value={l.qty_ordered} onChange={(e) => edLine(i, { qty_ordered: Math.max(0, Number(e.target.value) || 0) })} className="glass-input h-9 rounded-xl px-3 w-full text-right font-mono" /></td>
                        <td data-label="Unit cost" className="py-2 px-2">{(canCost || !l.id)
                          /* A role that can't see prices still gets a cost box on a NEW line (added by
                             hand or brought in by paste) — matching New PO — so it can see and set the
                             cost it just pasted. An EXISTING line's cost stays hidden ("—"). */
                          ? <input type="number" aria-label={`Unit cost, line ${i + 1}`} min={0} value={l.unit_cost ?? ""} placeholder="avg" title="Leave blank to use the product's average cost on receipt; type 0 for a free line" onChange={(e) => { const v = e.target.value; edLine(i, { unit_cost: v === "" ? "" : Math.max(0, Number(v) || 0) }); }} className="glass-input h-9 rounded-xl px-3 w-full text-right font-mono" />
                          : <span className="block sm:text-right text-ink-tertiary" title="You don't have permission to see or set prices">—</span>}</td>
                        <td className="py-2 px-1 text-center">{(l.qty_received || 0) === 0 && <button aria-label="Remove line" onClick={() => edDelLine(i)} className="text-ink-tertiary hover:text-rose-600"><M n="close" c="text-sm" /></button>}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <div className="flex items-center gap-4">
                <button onClick={edAddLine} className="text-xs font-semibold text-primary hover:underline flex items-center gap-1"><M n="add" c="text-sm" />Add line</button>
                <button onClick={() => setPasting((v) => !v)} className="text-xs font-semibold text-primary hover:underline flex items-center gap-1"><M n="content_paste" c="text-sm" />Paste from Excel</button>
              </div>
              {pasting && <PasteImport onAdd={edImport} onClose={() => setPasting(false)} canCreate={can("can_create_products")} />}

              {/* charges / landed cost */}
              <div className="rounded-2xl border border-slate-200/80 p-3 space-y-2">
                <div className="flex items-center justify-between"><span className="text-xs font-semibold text-ink-tertiary">Charges (shipping / customs)</span>
                  <button onClick={edAddCharge} className="text-xs font-semibold text-primary hover:underline">+ Add charge</button></div>
                {(ed.charges || []).length === 0 && <div className="text-xs text-ink-tertiary">No charges. Add freight/customs to include them in the PO total.</div>}
                {(ed.charges || []).map((c: any, i: number) => (
                  <div key={i} className="flex items-center gap-2">
                    <input value={c.label} onChange={(e) => edCharge(i, { label: e.target.value })} placeholder="Label" className="glass-input h-9 rounded-xl px-3 text-xs flex-1" />
                    <input type="number" min={0} value={c.amount} onChange={(e) => edCharge(i, { amount: Number(e.target.value) || 0 })} className="glass-input h-9 rounded-xl px-3 text-xs w-28 text-right font-mono" />
                    <button aria-label="Remove charge" onClick={() => edDelCharge(i)} className="text-ink-tertiary hover:text-rose-600"><M n="close" c="text-sm" /></button>
                  </div>
                ))}
                <label className="flex items-center gap-2 text-xs text-ink-secondary cursor-pointer pt-1"><input type="checkbox" checked={ed.charges_to_cost} onChange={(e) => edSet({ charges_to_cost: e.target.checked })} />Add these charges to the cost of each product when the order is received</label>
                {ed.charges_to_cost && (
                  <div className="flex items-center gap-2 pt-1 text-xs text-ink-secondary">
                    <span>Spread by</span>
                    <TeklySelect value={ed.alloc_basis || "value"} onChange={(e) => edSet({ alloc_basis: e.target.value })} className="glass-input h-9 rounded-xl px-3 text-xs">
                      <option value="value">Value (cost-weighted)</option>
                      <option value="qty">Quantity (per unit)</option>
                      <option value="weight">Weight (per kg)</option>
                    </TeklySelect>
                  </div>
                )}
              </div>

              <div><label className="block text-xs font-semibold text-ink-tertiary mb-1">Notes</label>
                <textarea value={ed.notes} onChange={(e) => edSet({ notes: e.target.value })} rows={2} className="glass-input rounded-xl px-3 py-2 text-xs w-full" /></div>
            </div>
          ) : <>
            {/* supplier doc row */}
            <div className="grid grid-cols-3 gap-3 text-xs">
              {[["Supplier invoice", po.supplier_invoice_no || ""], ["Invoice date", d(po.supplier_invoice_date)],
                ["Terms", po.on_credit ? "On credit" : "Paid / cash"]].filter(([, v]) => v).map(([l, v]) => (
                <div key={l} className="rounded-xl bg-slate-50/70 border border-slate-200/70 px-3 py-2">
                  <div className="text-xs font-semibold text-ink-tertiary">{l}</div>
                  <div className="text-ink-primary font-semibold mt-0.5">{v}</div>
                </div>
              ))}
            </div>

            {/* draft prompt — receiving opens once the PO is placed. H-37: an over-limit draft
                needs a manager's approval before it can be ordered. */}
            {st === "draft" && po.approval?.needs ? (
              po.approval.can_approve ? (
                <div className="rounded-xl bg-amber-50 border border-amber-200 px-3 py-2.5">
                  <div className="flex items-start gap-2">
                    <M n="gavel" c="text-base text-amber-700 mt-0.5" />
                    <span className="text-xs text-ink-secondary flex-1">This order is {money(po.total || 0)} — at or above your {money(po.approval.limit)} approval limit. Approve it to place the order.</span>
                  </div>
                  <div className="mt-2.5 flex items-center gap-2">
                    <button onClick={() => setStatus("ordered")} disabled={busy} className="h-9 px-3.5 rounded-xl bg-primary text-white text-xs font-semibold hover:bg-primary-container disabled:opacity-50">Approve &amp; order</button>
                    <button onClick={rejectPo} disabled={busy} className="h-9 px-3.5 rounded-xl border border-slate-200 bg-white text-ink-primary text-xs font-semibold hover:bg-slate-50 disabled:opacity-50">Decline</button>
                  </div>
                </div>
              ) : (
                <div className="flex items-start gap-2 rounded-xl bg-amber-50 border border-amber-200 px-3 py-2.5">
                  <M n="hourglass_empty" c="text-base text-amber-700 mt-0.5" />
                  <span className="text-xs text-ink-secondary flex-1">This order is {money(po.total || 0)} — at or above the {money(po.approval.limit)} approval limit{po.approval.pending ? " and has been sent for approval" : ""}. A manager with the “Approve purchase orders” permission must approve it before it can be ordered.</span>
                </div>
              )
            ) : st === "draft" ? (
              <div className="flex items-center gap-2 rounded-xl bg-slate-50 border border-slate-200 px-3 py-2.5">
                <M n="edit_note" c="text-base text-ink-tertiary" />
                <span className="text-xs text-ink-secondary flex-1">This PO is a draft. Edit it freely, then mark it as ordered to start receiving.</span>
                <button onClick={() => setStatus("ordered")} disabled={busy} className="hit44 h-9 px-3.5 rounded-xl bg-primary text-white text-xs font-semibold hover:bg-primary-container disabled:opacity-50">Mark as ordered</button>
              </div>
            ) : null}

            {/* barcode receiving */}
            {canReceive && (
              <div className="flex items-center gap-2 rounded-xl bg-blue-50/60 border border-blue-100 px-3 py-2">
                <M n="barcode_scanner" c="text-base text-primary" />
                <input value={scan} onChange={(e) => setScan(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter") onScan(scan); }}
                  placeholder="Scan or type a barcode / SKU to add 1 to receive" className="glass-input h-9 rounded-xl px-3 text-xs flex-1 font-mono" />
              </div>
            )}
            {canReceive && binsOn && (
              <div className="rounded-xl border border-slate-200 px-3 py-2">
                <div className="text-xs font-semibold text-ink-tertiary mb-1">Put away into a bin (optional, otherwise the location's default bin)</div>
                <BinScanField label="Into" current={recvBin} locationId={(po as any)?.location_id} onBin={setRecvBin} onClear={() => setRecvBin(null)} />
              </div>
            )}

            {/* lines + receive */}
            <div className="rounded-2xl border border-slate-200/80 overflow-hidden">
              <table className="stack-lines w-full text-left text-xs">
                <thead>
                  <tr className={theadRowClass}><th className="py-2.5 px-3">Product</th><th className="py-2.5 px-3 text-right">Ordered</th>
                    <th className="py-2.5 px-3 text-right">Received</th><th className="py-2.5 px-3 text-right">Unit cost</th>
                    {canReceive && <th className="py-2.5 px-3 text-right w-24">Receive now</th>}</tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {po.lines.map((l) => {
                    const remain = Math.max((l.qty_ordered || 0) - (l.qty_received || 0), 0);
                    const scanRow = canReceive && l.serialized && remain > 0;
                    return (<Fragment key={l.id}>
                      <tr className={scanRow ? "border-b-0" : undefined}>
                        <td className="py-2.5 px-3 font-semibold text-ink-primary">{l.part || l.part_id}{l.serialized && <span className="ml-1.5 text-xs font-semibold px-1.5 py-0.5 rounded bg-slate-100 text-ink-secondary">Serial-tracked</span>}
                          {canReceive && remain > 0 && bins.length > 0 && (
                            <div className="mt-1.5 flex items-center gap-2 font-normal max-sm:flex-col max-sm:items-stretch max-sm:gap-1">
                              <label htmlFor={`po-bin-${l.id}`} className="shrink-0 text-ink-secondary">Into bin</label>
                              <div className="min-w-[96px] max-w-[190px] flex-1"><BinSelect id={`po-bin-${l.id}`} aria-label={`Bin for ${l.part || "this line"}`} bins={bins} value={lineBin[l.id] || ""}
                                onChange={(v) => setLineBin((m) => ({ ...m, [l.id]: v }))} auto={recvBin ? `${recvBin.name} (as above)` : undefined} /></div>
                            </div>
                          )}</td>
                        <td data-label="Ordered" className="py-2.5 px-3 text-right tabular-nums">{l.qty_ordered}</td>
                        <td data-label="Received" className="py-2.5 px-3 text-right tabular-nums">{l.qty_received || 0}{remain > 0 && (l.qty_received || 0) > 0 ? <span className="text-xs text-amber-600"> · {remain} left</span> : null}</td>
                        <td data-label="Unit cost" className="py-2.5 px-3 text-right tabular-nums">{!canCost
                          /* No price permission: the cost is redacted server-side (arrives null), which
                             must read as "—", not "avg". "avg" means a truly blank line to a role that
                             CAN see prices. */
                          ? <span className="text-ink-tertiary" title="You don't have permission to see prices">—</span>
                          : l.unit_cost == null ? <span className="text-ink-tertiary" title="No cost set — the average cost is used on receipt">avg</span> : money(l.unit_cost)}</td>
                        {canReceive && <td data-label="Receive now" className="py-2.5 px-3 text-right">
                          {l.serialized
                            ? <span className="tabular-nums font-semibold text-ink-primary" title="One per scanned serial">{(serials[l.id] || []).length}</span>
                            : <input type="number" min={0} max={remain} value={recv[l.id] ?? 0}
                                onChange={(e) => { setErr(null); setRecv({ ...recv, [l.id]: Math.max(0, Math.min(remain, Number(e.target.value) || 0)) }); }}
                                disabled={remain === 0} aria-label={`Receive now: ${l.part || "line"}`}
                                className="glass-input h-9 rounded-xl px-3 w-20 max-sm:w-full text-right tabular-nums disabled:opacity-40" />}
                        </td>}
                      </tr>
                      {scanRow && (
                        <tr><td colSpan={5} className="px-3 pb-3 pt-0">
                          <SerialEntry value={serials[l.id] || []} target={remain} partId={l.part_id}
                            others={Object.entries(serials).flatMap(([id, v]) => id !== l.id ? v : [])}
                            onChange={(v) => { setErr(null); setSerials((m) => ({ ...m, [l.id]: v })); }}
                            onState={(st2) => setSerState((m) => ({ ...m, [l.id]: { blocked: st2.blocked, checking: st2.checking } }))} />
                        </td></tr>
                      )}
                    </Fragment>);
                  })}
                </tbody>
              </table>
            </div>

            {/* charges + totals */}
            <div className="ml-auto w-full max-w-[280px] text-xs space-y-1">
              {/* A role that can't see prices sees "—" for every money figure, not a redacted ₹0. */}
              <div className="flex justify-between text-ink-secondary"><span>Subtotal</span><span className="tabular-nums">{canCost ? money(po.subtotal) : "—"}</span></div>
              {canCost && (po.charges || []).map((c, i) => (
                <div key={i} className="flex justify-between text-ink-tertiary"><span>{c.label}</span><span className="tabular-nums">{money(c.amount)}</span></div>
              ))}
              {canCost && po.charges_to_cost && (po.charges_total || 0) > 0 && <div className="text-xs text-ink-tertiary italic">Charges added to the cost of each product</div>}
              <div className="flex justify-between font-semibold text-ink-primary border-t border-slate-200 pt-1"><span>Total</span><span className="tabular-nums">{canCost ? money(po.total) : "—"}</span></div>
            </div>

            {/* 144ap — In transit ("on the water") + late-freight recost */}
            {(() => {
              const inTransitQty = (po.lines || []).reduce((n, l) => n + Math.max((l.qty_ordered || 0) - (l.qty_received || 0), 0), 0);
              const inTransitVal = (po.lines || []).reduce((n, l) => n + Math.max((l.qty_ordered || 0) - (l.qty_received || 0), 0) * (l.unit_cost || 0), 0);
              const anyRecvd = (po.lines || []).some((l) => (l.qty_received || 0) > 0);
              if (!inTransitQty && !anyRecvd) return null;
              return (
                <div className="rounded-2xl border border-slate-200/80 p-4 space-y-3">
                  {inTransitQty > 0 && (
                    <div className="flex items-center gap-2 text-xs">
                      <span className="text-ink-secondary font-semibold">On the water:</span>
                      <span className="text-ink-primary font-semibold">{inTransitQty} unit{inTransitQty === 1 ? "" : "s"}</span>
                      {canCost && <span className="tabular-nums text-ink-tertiary">· {money(inTransitVal)}</span>}
                      {po.expected_at && <span className="text-ink-tertiary ml-auto">ETA {d(po.expected_at)}</span>}
                    </div>
                  )}
                  {anyRecvd && (
                    <div className="flex items-end gap-2 pt-1 border-t border-slate-100">
                      <div className="flex-1">
                        <label className="block text-xs font-semibold text-ink-tertiary mb-1 flex items-center gap-1"><M n="paid" c="text-sm text-primary" />Freight bill arrived late?</label>
                        <input type="number" min={0} value={freight} onChange={(e) => setFreight(e.target.value)} placeholder="Shipping / customs amount"
                          className="glass-input h-9 rounded-xl px-3 text-xs w-full tabular-nums" />
                      </div>
                      <button onClick={addFreightRecost} disabled={busy || !freight} className={buttonClass("primary", "md")}>Add &amp; recost stock</button>
                    </div>
                  )}
                  {anyRecvd && <div className="text-xs text-ink-tertiary">Spreads the freight into the cost of stock you've already received. Inventory value updates straight away.</div>}
                </div>
              );
            })()}

            {/* three-way match: ordered vs received vs supplier-invoiced (all money → price permission) */}
            {canCost && po.match && po.match.status !== "pending" && (
              <div className="rounded-2xl border border-slate-200/80 p-4 space-y-2.5">
                <div className="flex items-center gap-1.5 text-xs font-semibold text-ink-tertiary ">
                  <M n="rule" c="text-sm text-primary" />Three-way match
                </div>
                <div className="grid grid-cols-3 gap-2 text-xs">
                  <div><div className="text-xs text-ink-tertiary ">Ordered</div><div className="tabular-nums font-semibold text-ink-primary">{po.match.ordered_qty}</div></div>
                  <div><div className="text-xs text-ink-tertiary ">Received</div>
                    <div className={`tabular-nums font-semibold ${po.match.qty_variance !== 0 ? "text-rose-600" : "text-ink-primary"}`}>{po.match.received_qty}{po.match.qty_variance !== 0 && <span className="text-xs"> ({po.match.qty_variance > 0 ? "+" : ""}{po.match.qty_variance})</span>}</div></div>
                  <div><div className="text-xs text-ink-tertiary ">Expected cost</div><div className="tabular-nums font-semibold text-ink-primary">{money(po.match.expected_cost)}</div></div>
                </div>
                <div className="flex items-end gap-2 pt-1">
                  <div className="flex-1">
                    <label className="block text-xs font-semibold text-ink-tertiary mb-1">Supplier invoice total</label>
                    <input type="number" min={0} value={inv} onChange={(e) => setInv(e.target.value)} placeholder="What they billed you"
                      className="glass-input h-9 rounded-xl px-3 text-xs w-full tabular-nums" />
                  </div>
                  <button onClick={saveInvoice} disabled={busy} className="hit44 h-9 px-3.5 rounded-xl bg-slate-100 text-ink-primary text-xs font-semibold hover:bg-slate-200 disabled:opacity-50">Save</button>
                </div>
                <div className="flex items-center gap-2 pt-1">
                  {po.supplier_invoice_file ? (
                    <button onClick={() => openAuthedDoc(po.supplier_invoice_file!.url).catch(() => flash("Could not open file"))}
                      className="text-xs font-semibold text-primary hover:underline flex items-center gap-1"><M n="description" c="text-sm" />{po.supplier_invoice_file.name || "Supplier invoice"}</button>
                  ) : <span className="text-xs text-ink-tertiary">No invoice file attached.</span>}
                  <label className="ml-auto text-xs font-semibold text-primary hover:underline cursor-pointer flex items-center gap-1">
                    <M n="attach_file" c="text-sm" />{po.supplier_invoice_file ? "Replace" : "Attach PDF"}
                    <input type="file" accept="application/pdf,image/*" className="hidden" onChange={(e) => { const f = e.target.files?.[0]; if (f) attachInvoice(f); e.target.value = ""; }} />
                  </label>
                </div>
                {po.match.price_variance != null && po.match.price_variance !== 0 && (
                  <div className="text-xs text-rose-600 font-semibold flex items-center gap-1"><M n="report" c="text-sm" />
                    Billed {money(po.match.invoiced_total || 0)}, {po.match.price_variance > 0 ? "over" : "under"} expected by {money(Math.abs(po.match.price_variance))}</div>
                )}
                {po.match.status === "matched" && <div className="text-xs text-emerald-700 font-semibold flex items-center gap-1"><M n="verified" c="text-sm" />Order, receipt and invoice all agree.</div>}
              </div>
            )}

            {/* receipt timeline */}
            {receipts.length > 0 && (
              <div className="rounded-2xl border border-slate-200/80 p-4">
                <div className="flex items-center gap-1.5 text-xs font-semibold text-ink-tertiary mb-2"><M n="history" c="text-sm text-primary" />Receipt history</div>
                <div className="divide-y divide-slate-100">
                  {receipts.map((r) => (
                    <div key={r.id} className="flex items-center gap-3 py-1.5 text-xs">
                      <span className="tabular-nums text-ink-tertiary w-[92px] shrink-0">{d(r.at)}</span>
                      <span className="text-ink-secondary flex-1 truncate">{r.part}{r.by ? ` · ${r.by}` : ""}</span>
                      <span className="tabular-nums text-ink-primary">+{r.qty}</span>
                      <span className="tabular-nums text-ink-tertiary w-16 text-right">{canCost ? money(r.unit_cost) : "—"}</span>
                    </div>
                  ))}
                </div>
              </div>
            )}

            {po.notes && <div className="text-xs text-ink-secondary"><span className="font-semibold text-ink-tertiary text-xs block mb-0.5">Notes</span>{po.notes}</div>}
          </>}
        {/* Success/info toast: sticks to the bottom of the scrolling body, which ends where the footer
            begins, so it floats just above the footer at any footer height — no fixed height, wraps if long. */}
        {toast && <div className="sticky bottom-3 mx-auto w-fit max-w-[90%] bg-ink-primary text-white text-xs font-semibold px-3.5 py-2 rounded-xl shadow-clay-card text-center z-10">{toast}</div>}
    </Drawer>
  );
}
