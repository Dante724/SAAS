import { useEffect, useRef, useState } from "react";
import { useSearchParams } from "react-router-dom";
import LinkFilter from "../../components/LinkFilter";
import { controlClass } from "../../components/ControlButton";
import { INVOICE_STATUS } from "../../lib/linkFilters";
import TeklySelect from "../../components/TeklySelect";
import Shell, { M } from "../../components/Shell";
import Tabs from "../../components/Tabs";
import EmptyState from "../../components/EmptyState";
import DateField from "../../components/DateField";
import CatalogPicker from "../../components/CatalogPicker";
import BulkPrintDialog from "../../components/BulkPrintDialog";
import Pager from "../../components/Pager";
import { buttonClass } from "../../components/Button";
import DataTable, { useColumnPrefs, type ColumnDef } from "../../components/DataTable";
import SelectionMenu, { useSelectionMenu } from "../../components/SelectionMenu";
import { useServerPage } from "../../hooks/useServerPage";
import { api, openAuthedDoc } from "../../api/client";
import { humanize } from "../../lib/humanize";
import { alertDialog, confirmDialog } from "../../lib/dialog";
import { useMe } from "../../context/Me";
import InvoiceDrawer from "./InvoiceDrawer";
import CreditNotesList from "./CreditNotesList";
import { Avatar } from "../orders/look";
import { DISPLAY_MODES, Drawer, cash, ErrorNote, MoreMenu, StatusPill, btnGhost, btnPrimary, daysLate, fmtDate, inputCls, isVoid, labelCls, lateText, sendInvoice, type MenuItem } from "./billing";
import { loadFailed } from "../../lib/notice";
import { laborText } from "../../lib/labor";
import { Badge } from "../../components/Card";
import { TableCount, useClientSort } from "../../components/Table";
import { selectOnFocus } from "../../lib/numberField";

// Invoices are day-to-day front-desk work (issue, take payment, resend), so they get their own
// page next to Sales instead of a tab inside Finance — which also kept staff who only need
// invoices out of P&L and payroll. Finance links here from its Outstanding figure.
type Invoice = { id: string; invoice_number?: string; status?: string; total?: number; amount_paid?: number; credited?: number; balance_due?: number; order_number?: string; issued_at?: string; created_at?: string; due_at?: string | null; client_name?: string | null; einvoice_status?: string; einvoice_number?: string };
const INV_PAGE_SIZE = 50;


export default function InvoicesHub() {
  // One server page at a time (the API serves at most 200 rows per request).
  // ?status=unpaid|overdue comes with a link from Home; it stays in the address until it is cleared.
  const [sp, setSp] = useSearchParams();
  const linkStatus = INVOICE_STATUS[sp.get("status") || ""] ? sp.get("status")! : "";
  const clearLink = () => setSp((p) => { p.delete("status"); return p; }, { replace: true });
  const ip = useServerPage<Invoice>("/finance/invoices", linkStatus ? { status: linkStatus } : {}, { pageSize: INV_PAGE_SIZE });
  const invoices = ip.rows;
  const [newInv, setNewInv] = useState(false);
  const [invSel, setInvSel] = useState<Set<string>>(new Set());
  const [invPrint, setInvPrint] = useState(false);
  const rowMenu = useSelectionMenu();
  // E-invoicing (Peppol, ZATCA, …) only where the shop's region has a standard; US/CA have none.
  const [einv, setEinv] = useState(false);
  const reloadInvoices = () => ip.reload();
  const { can } = useMe();
  // Deleting cancels an invoice nobody has paid on (the API refuses one with payments).
  async function deleteInvoice(i: Invoice) {
    if (!(await confirmDialog(`Delete invoice ${i.invoice_number}? It stays on record as cancelled and is no longer owed.`, { title: "Delete invoice", confirmLabel: "Delete", danger: true }))) return;
    try { await api.del(`/finance/invoices/${i.id}`); reloadInvoices(); }
    catch (e: any) { await alertDialog(e.message || "Could not delete the invoice"); }
  }
  useEffect(() => {
    api.get<any>("/regions/pack").then((p) => setEinv(!!p?.einvoice?.standard && p.einvoice.standard !== "none")).catch(() => setEinv(false));
  }, []);
  // Busy guard: the ref blocks a second click landing before React re-renders the disabled button.
  const [issuingId, setIssuingId] = useState<string | null>(null); const issuingRef = useRef(false);
  async function issueEinvoice(id: string) {
    if (issuingRef.current) return;
    issuingRef.current = true; setIssuingId(id);
    try { await api.post(`/finance/invoices/${id}/einvoice`, {}); await reloadInvoices(); }
    catch (e: any) { await alertDialog(e.message || "Could not issue the e-invoice"); }
    finally { issuingRef.current = false; setIssuingId(null); }
  }
  async function markEinvoiceCleared(id: string) {
    try { await api.patch(`/finance/invoices/${id}/einvoice`, { status: "cleared" }); reloadInvoices(); }
    catch { await alertDialog("Could not update status"); }
  }
  // I6 — send from the list; the answer says plainly if it didn't reach the customer.
  async function sendFromList(i: Invoice, way: "email" | "sms") {
    try { const r = await sendInvoice(i.id, way); await alertDialog(r.text, r.tone ? "Not sent" : "Invoice sent"); reloadInvoices(); }
    catch (e: any) { await alertDialog(e.message || "Couldn't send the invoice"); }
  }
  // Extra row actions live in "⋮"; the row itself opens the invoice.
  // On phones the e-invoice column isn't there, so its actions join the menu.
  const rowActions = (i: Invoice, phone = false): MenuItem[] => [
    ...(phone && einv ? [
      { label: "Issue e-invoice", icon: "send", onClick: () => { issueEinvoice(i.id); }, hidden: !!i.einvoice_status && i.einvoice_status !== "none", disabled: !!issuingId },
      { label: "Download e-invoice XML", icon: "download", onClick: () => { openAuthedDoc(`/finance/invoices/${i.id}/einvoice.xml`).catch(() => alertDialog("Could not open e-invoice")); }, hidden: !i.einvoice_status || i.einvoice_status === "none" },
      { label: "Mark e-invoice cleared", icon: "check", onClick: () => { markEinvoiceCleared(i.id); }, hidden: i.einvoice_status !== "issued" },
    ] : []),
    { label: "Send by email", icon: "mail", onClick: () => { sendFromList(i, "email"); }, hidden: isVoid(i.status) },
    { label: "Send by text", icon: "sms", onClick: () => { sendFromList(i, "sms"); }, hidden: isVoid(i.status) },
    { label: "Print / PDF", icon: "print", onClick: () => { openAuthedDoc(`/print/invoices/${i.id}`).catch(() => alertDialog("Could not open invoice PDF")); } },
    { label: "Delete invoice", icon: "delete", danger: true, onClick: () => { deleteInvoice(i); },
      hidden: !can("can_delete_invoices") || ["cancelled", "canceled"].includes(i.status || "") || !!(i.amount_paid || 0) || !!(i.credited || 0) },
  ];
  const mayCreate = can("can_create_invoices");   // without it the create buttons are left out (like Orderry)
  const pageInv = invoices || [];
  const invColDefs: ColumnDef<Invoice>[] = [
    { key: "sel", label: <input type="checkbox" aria-label="Select all" checked={!!invoices?.length && invoices.every((i) => invSel.has(i.id))} onChange={(e) => setInvSel((s) => { const n = new Set(s); (invoices || []).forEach((i) => (e.target.checked ? n.add(i.id) : n.delete(i.id))); return n; })} />, width: 40, resizable: false, draggable: false,
      render: (i) => <span onClick={(e) => e.stopPropagation()}><input type="checkbox" aria-label="Select row" checked={invSel.has(i.id)} onChange={() => setInvSel((s) => { const n = new Set(s); n.has(i.id) ? n.delete(i.id) : n.add(i.id); return n; })} /></span> },
    { key: "invoice", label: "Invoice", sortField: "invoice_number", width: 110, render: (i) => <button onClick={(e) => { e.stopPropagation(); setOpenInv(i.id); }} className="tabular-nums font-semibold text-primary whitespace-nowrap hover:underline">{i.invoice_number}</button> },
    { key: "customer", label: "Customer", width: 180, render: (i) => i.client_name
      ? <span className="flex items-center gap-2 min-w-0"><Avatar name={i.client_name} size={24} /><span className="font-semibold text-ink-primary truncate">{i.client_name}</span></span>
      : <span className="flex items-center gap-2 text-ink-tertiary"><Avatar name={null} size={24} />Walk-in</span> },
    { key: "date", label: "Date", sortField: "issued_at", width: 100, render: (i) => <span className="whitespace-nowrap tabular-nums">{fmtDate(i.issued_at || i.created_at)}</span> },
    { key: "job", label: "Job", width: 100, render: (i) => <span className="tabular-nums text-ink-tertiary">{i.order_number || "—"}</span> },
    { key: "status", label: "Status", width: 100, render: (i) => <StatusPill status={i.status} label={humanize(i.status)} /> },
    { key: "total", label: "Total", sortField: "total", num: true, width: 100, render: (i) => <span className="font-semibold text-ink-primary">{cash(i.total)}</span> },
    { key: "paid", label: "Paid", num: true, width: 90, render: (i) => <span className="text-ink-secondary">{cash(i.amount_paid)}</span> },
    { key: "balance", label: "Balance", sortField: "balance_due", num: true, width: 110, render: (i) => {
      const late = daysLate(i);
      const owed = (i.balance_due || 0) > 0;
      return <>
        <span data-testid="row-balance" className={`block tabular-nums ${late ? "font-semibold text-rose-600" : owed ? "font-semibold text-ink-primary" : "text-ink-tertiary"}`}>{cash(i.balance_due)}</span>
        {late > 0 && <span className="block text-xs text-rose-600">{lateText(late)}</span>}
      </>;
    } },
    ...(einv ? [{ key: "einvoice", label: "E-invoice", width: 140, resizable: false, render: (i: Invoice) => (
      <span onClick={(e) => e.stopPropagation()}>
        {(!i.einvoice_status || i.einvoice_status === "none") ? (
          <button onClick={() => issueEinvoice(i.id)} disabled={!!issuingId} className="hit44 h-8 px-3 rounded-xl border border-slate-200 bg-white text-ink-secondary text-xs font-semibold hover:bg-slate-50 disabled:opacity-50">{issuingId === i.id ? "Issuing…" : "Issue e-invoice"}</button>
        ) : (
          <span className="flex items-center gap-1.5">
            <Badge tone={i.einvoice_status === "cleared" ? "success" : i.einvoice_status === "rejected" ? "danger" : "neutral"} size="sm">{humanize(i.einvoice_status)}</Badge>
            <button aria-label="Download XML" onClick={() => openAuthedDoc(`/finance/invoices/${i.id}/einvoice.xml`).catch(() => alertDialog("Could not open e-invoice"))} title="Download XML" className="p-1 rounded-lg text-ink-tertiary hover:text-primary hover:bg-slate-100"><M n="download" c="text-sm" /></button>
            {i.einvoice_status === "issued" && <button aria-label="Mark cleared" onClick={() => markEinvoiceCleared(i.id)} title="Mark cleared" className="p-1 rounded-lg text-ink-tertiary hover:text-emerald-600 hover:bg-slate-100"><M n="check" c="text-sm" /></button>}
          </span>
        )}
      </span>
    ) }] : []),
    { key: "actions", label: <span className="sr-only">Actions</span>, width: 56, resizable: false, draggable: false, render: (i) => <span onClick={(e) => e.stopPropagation()}><MoreMenu className="inline-block" label={`More actions for ${i.invoice_number}`} items={rowActions(i)} /></span> },
  ];
  const invSort = useClientSort<Invoice>();
  const invColPrefs = useColumnPrefs("invoices-list", invColDefs);
  const [openInv, setOpenInv] = useState<string | null>(null);
  const [view, setView] = useState<"invoices" | "credit_notes">("invoices");

  return (
    <Shell title="Invoices">
      <div className="flex-1 overflow-y-auto px-4 sm:px-6 py-5 space-y-4">
          {can("can_view_credit_notes") && (
            <Tabs label="Billing documents" value={view} onChange={setView}
              tabs={[{ id: "invoices", label: "Invoices" }, { id: "credit_notes", label: "Credit notes" }]} />
          )}
          {view === "credit_notes" ? <CreditNotesList /> : <>
          {mayCreate && <div className="flex items-center gap-2">
            {mayCreate && <button aria-label="New invoice" onClick={() => setNewInv(true)} className={btnPrimary}><M n="add" c="text-sm" />Invoice</button>}
          </div>}
          {linkStatus && <div><LinkFilter label={INVOICE_STATUS[linkStatus]} onClear={clearLink} /></div>}
          {invoices?.length === 0 && !ip.err && linkStatus ? (
            <div className="bg-white rounded-2xl border border-slate-200/90">
              <EmptyState size="section" icon={<M n="receipt_long" c="text-lg" />} title={linkStatus === "overdue" ? "No invoices are overdue" : "No invoices are unpaid"}
                action={<button onClick={clearLink} className={controlClass("plain", false, "max-sm:h-11")}>Show all invoices</button>} />
            </div>
          ) : invoices?.length === 0 && !ip.err ? (
            <div className="bg-white rounded-2xl border border-slate-200/90">
              <EmptyState size="section" icon={<M n="receipt_long" c="text-lg" />} title="No invoices yet"
                body="Invoices you send show here, with what each customer has paid and what they still owe."
                action={mayCreate ? <button onClick={() => setNewInv(true)} className={btnPrimary}><M n="add" c="text-sm" />Create your first invoice</button> : undefined} />
            </div>
          ) : (
          <div className="bg-white rounded-2xl border border-slate-200/90 overflow-hidden">
            {/* Phones: one card per invoice instead of the wide table. */}
            <ul className="sm:hidden divide-y divide-slate-100" aria-label="Invoices">
              {!invoices && !ip.err && <li className="p-4 text-xs text-ink-tertiary">Loading invoices…</li>}
              {ip.err && <li className="p-4 text-xs text-rose-600">{ip.err}</li>}
              {pageInv.map((i) => {
                const late = daysLate(i);
                return (
                  <li key={i.id} className="flex items-start">
                    <button onClick={() => setOpenInv(i.id)} className="flex-1 min-w-0 text-left pl-4 pr-1 py-3 flex flex-col gap-1 hover:bg-slate-50/80">
                      <span className="flex items-center gap-2">
                        <span className="tabular-nums font-semibold text-primary text-xs whitespace-nowrap">{i.invoice_number}</span>
                        <StatusPill status={i.status} label={humanize(i.status)} />
                        <span className="ml-auto text-xs text-ink-tertiary whitespace-nowrap">{fmtDate(i.issued_at || i.created_at)}</span>
                      </span>
                      <span className="flex items-baseline gap-2">
                        <span className="text-sm font-semibold text-ink-primary truncate">{i.client_name || "Walk-in"}</span>
                        <span className="ml-auto tabular-nums font-semibold text-ink-primary text-sm">{cash(i.total)}</span>
                      </span>
                      <span className="flex items-baseline gap-2 text-xs">
                        <span className="text-ink-tertiary truncate">{i.order_number ? <span className="tabular-nums">{i.order_number}</span> : "No job"}</span>
                        <span className={`ml-auto tabular-nums whitespace-nowrap ${late ? "text-rose-600 font-semibold" : "text-ink-tertiary"}`}>
                          {(i.balance_due || 0) > 0 ? <>{cash(i.balance_due)} owed{late ? ` · ${lateText(late)}` : ""}</> : "Nothing owed"}
                        </span>
                      </span>
                    </button>
                    <MoreMenu className="mt-2 mr-2" label={`More actions for ${i.invoice_number}`} items={rowActions(i, true)} />
                  </li>
                );
              })}
            </ul>
            <SelectionMenu menu={rowMenu} count={invSel.size} onClear={() => setInvSel(new Set())} items={[{ label: "Print", icon: "print", onClick: () => setInvPrint(true) }]} />
            <div className="hidden sm:block">
              <DataTable<Invoice>
                columns={invColPrefs.columns}
                columnWidths={invColPrefs.columnWidths}
                onResize={invColPrefs.onResize}
                onReorder={invColPrefs.onReorder}
                allColumns={invColPrefs.allColumns}
                hidden={invColPrefs.hidden}
                onToggleColumn={invColPrefs.toggleColumn}
                rows={invSort.sorted(pageInv, (row, field) => row[field as keyof Invoice])}
                rowKey={(i) => i.id}
                sort={invSort.sort}
                onSort={invSort.onSort}
                loading={!invoices}
                error={ip.err ? <div className="py-6 px-4 text-rose-600">{ip.err}</div> : undefined}
                onRowClick={(i) => setOpenInv(i.id)}
                selection={{ count: invSel.size, onClear: () => setInvSel(new Set()), label: "Selected invoices", actions: <>
                  <button onClick={() => setInvPrint(true)} className={buttonClass("secondary", "sm")}><M n="print" c="text-sm" />Print</button>
                </> }}
                onRowContextMenu={(i, e) => { if (invSel.has(i.id)) rowMenu.openAt(e); }}
                rowClassName={(i) => invSel.has(i.id) ? "bg-primary/5" : ""}
              />
            </div>
            {invoices && <TableCount total={ip.total} noun="invoices" />}
            {invoices && invoices.length > 0 && <Pager total={ip.total} page={ip.page} pageSize={ip.pageSize} onPage={ip.setPage} noun="invoices" />}
          </div>
          )}
          </>}
      </div>
      {openInv && <InvoiceDrawer id={openInv} onClose={() => setOpenInv(null)} onChanged={reloadInvoices} />}
      {newInv && <NewInvoiceDrawer onClose={() => setNewInv(false)} onCreated={() => { setNewInv(false); reloadInvoices(); }} />}
      <BulkPrintDialog open={invPrint} onClose={() => setInvPrint(false)} ids={[...invSel]} noun="invoice"
        endpoint="/documents/render-invoice-batch" idKey="invoice_ids"
        docTypes={["invoice"]} copies={false} />
    </Shell>
  );
}

/* ── New invoice drawer: client + free-form lines → POST /finance/invoices ── */
function NewInvoiceDrawer({ onClose, onCreated }: { onClose: () => void; onCreated: () => void }) {
  const [clients, setClients] = useState<{ id: string; name?: string }[]>([]);
  const [clientId, setClientId] = useState("");
  const [comment, setComment] = useState("");
  const [due, setDue] = useState("");
  const [lines, setLines] = useState<{ kind: string; description: string; qty: number; unit_price: number }[]>([{ kind: "custom", description: "", qty: 1, unit_price: 0 }]);
  const [discount, setDiscount] = useState(0); const [tax, setTax] = useState(0); // percentages; the invoice stores the amounts
  const [mode, setMode] = useState("detailed");   // starts at the shop's default (Settings › Finance)
  const [busy, setBusy] = useState(false); const [err, setErr] = useState<string | null>(null);
  useEffect(() => { api.get<{ items: any[] }>("/clients?limit=200").then((r) => setClients(r.items || [])).catch(loadFailed("contacts")); }, []);
  useEffect(() => { api.get<any>("/staff/company").then((c) => { if (c?.default_invoice_display) setMode(c.default_invoice_display); }).catch(() => { /* silent: defaults to the standard layout */ }); }, []);
  // B4: start at the shop's default tax when it is added on top (sales tax). A VAT-inclusive default
  // stays at 0%: these prices already contain it.
  useEffect(() => { api.get<{ items: { is_default?: boolean; rate?: number; mode?: string }[] }>("/catalog/taxes").then((r) => { const t = (r.items || []).find((x) => x.is_default); if (t && t.mode !== "included" && t.rate) setTax((cur) => cur || Number(t.rate)); }).catch(() => { /* silent: tax starts at 0% */ }); }, []);
  const setLine = (i: number, k: string, v: any) => setLines(lines.map((l, j) => j === i ? { ...l, [k]: v } : l));
  const subtotal = lines.reduce((s, l) => s + (Number(l.qty) || 0) * (Number(l.unit_price) || 0), 0);
  const discountAmt = +(subtotal * (Number(discount) || 0) / 100).toFixed(2);
  const taxAmt = +((subtotal - discountAmt) * (Number(tax) || 0) / 100).toFixed(2);
  const total = +(subtotal - discountAmt + taxAmt).toFixed(2); // matches backend: subtotal − discount + tax
  async function save() {
    const clean = lines.filter((l) => l.description.trim() && l.qty > 0);
    if (!clean.length) { setErr("Add at least one line."); return; }
    setBusy(true); setErr(null);
    try {
      await api.post("/finance/invoices", { client_id: clientId || null, comment, due_at: due || null, display_mode: mode,
        discount_pct: Number(discount) || 0, tax_pct: Number(tax) || 0,
        lines: clean.map((l) => ({ kind: l.kind || "custom", description: l.description.trim(), qty: Number(l.qty), unit_price: Number(l.unit_price) })) });
      onCreated();
    } catch (e: any) { setErr(e.message || "Could not create invoice"); setBusy(false); }
  }
  return (
    <Drawer label="New invoice" title="New invoice" width={520} onClose={onClose}
      footer={<><button onClick={save} disabled={busy} className={btnPrimary}>{busy ? "Saving…" : "Create invoice"}</button><button onClick={onClose} className={btnGhost}>Cancel</button></>}>
      <ErrorNote msg={err} />
      <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
        <div><label htmlFor="ni-client" className={labelCls}>Customer</label>
          <TeklySelect id="ni-client" value={clientId} onChange={(e) => setClientId(e.target.value)} className={inputCls}><option value="">Walk-in / none</option>{clients.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}</TeklySelect></div>
        <div><span className={labelCls}>Due date</span>
          <DateField mode="date" value={due} onChange={setDue} /></div>
      </div>
      <div>
        <div className="mb-2"><CatalogPicker placeholder="Add from catalog (service / product)…" onPick={(i) => setLines((ls) => [...ls.filter((l) => l.description.trim() || l.unit_price), { kind: i.kind, description: i.name, qty: 1, unit_price: i.price || 0 }])} /></div>
        <div className="flex items-center justify-between mb-1"><span className={labelCls}>Lines</span><button onClick={() => setLines([...lines, { kind: "custom", description: "", qty: 1, unit_price: 0 }])} className="text-primary text-xs font-semibold flex items-center gap-1"><M n="add" c="text-sm" />Add line</button></div>
        <div className="space-y-2">
          {lines.map((l, i) => (
            <div key={i} className="grid grid-cols-[auto_4rem_1fr_auto] sm:flex items-center gap-2 pb-2 border-b border-slate-100 last:border-0 sm:pb-0 sm:border-0">
              <TeklySelect value={l.kind} onChange={(e) => setLine(i, "kind", e.target.value)} title="Line type" aria-label={`Line ${i + 1} type`} className={`${inputCls} !w-auto !px-2`}><option value="custom">Custom</option><option value="service">Service</option><option value="product">Product</option><option value="labor">{laborText("Labor")}</option></TeklySelect>
              <input value={l.description} onChange={(e) => setLine(i, "description", e.target.value)} placeholder="Description" aria-label={`Line ${i + 1} description`} className={`${inputCls} col-span-4 order-first sm:order-none sm:!w-auto sm:flex-1 sm:min-w-[140px]`} />
              <input type="number" min={0} value={l.qty} onFocus={selectOnFocus} onChange={(e) => setLine(i, "qty", Number(e.target.value))} title="Qty" aria-label={`Line ${i + 1} quantity`} className={`${inputCls} sm:!w-16 text-right tabular-nums`} />
              <input type="number" min={0} value={l.unit_price} onFocus={selectOnFocus} onChange={(e) => setLine(i, "unit_price", Number(e.target.value))} placeholder="Price" aria-label={`Line ${i + 1} price`} className={`${inputCls} sm:!w-24 text-right tabular-nums`} />
              <button aria-label="Delete" onClick={() => setLines(lines.filter((_, j) => j !== i))} className="w-9 h-9 rounded-lg hover:bg-rose-50 text-ink-tertiary hover:text-rose-600 flex items-center justify-center"><M n="delete" c="text-sm" /></button>
            </div>
          ))}
        </div>
        <div className="grid grid-cols-2 gap-3 mt-3">
          <div><label htmlFor="ni-discount" className={labelCls}>Discount %</label><input id="ni-discount" type="number" min={0} max={100} value={discount} onFocus={selectOnFocus} onChange={(e) => setDiscount(Number(e.target.value))} className={`${inputCls} text-right tabular-nums`} /></div>
          <div><label htmlFor="ni-tax" className={labelCls}>Tax %</label><input id="ni-tax" type="number" min={0} value={tax} onFocus={selectOnFocus} onChange={(e) => setTax(Number(e.target.value))} className={`${inputCls} text-right tabular-nums`} /></div>
        </div>
        <dl className="mt-3 rounded-xl bg-slate-50 border border-slate-200 p-3 space-y-1.5 text-sm">
          <div className="flex justify-between text-ink-secondary"><dt>Subtotal</dt><dd className="tabular-nums text-ink-primary">{cash(subtotal)}</dd></div>
          {discountAmt > 0 && <div className="flex justify-between text-ink-secondary"><dt>Discount ({discount}%)</dt><dd className="tabular-nums text-ink-primary">−{cash(discountAmt)}</dd></div>}
          {taxAmt > 0 && <div className="flex justify-between text-ink-secondary"><dt>Tax ({tax}%)</dt><dd className="tabular-nums text-ink-primary">{cash(taxAmt)}</dd></div>}
          <div className="pt-1.5 border-t border-slate-200 flex justify-between items-baseline"><dt className="font-semibold text-ink-primary">Total</dt><dd className="tabular-nums text-base font-semibold text-ink-primary">{cash(total)}</dd></div>
        </dl>
      </div>
      <div>
        <span className={labelCls}>Display on the invoice</span>
        <div role="radiogroup" aria-label="Display on the invoice" className="grid grid-cols-3 gap-1 rounded-xl bg-slate-100 p-1">
          {DISPLAY_MODES.map((m) => <button key={m.key} type="button" role="radio" aria-checked={mode === m.key} title={m.hint} onClick={() => setMode(m.key)}
            className={`hit44 px-2 py-1.5 rounded-lg text-xs font-semibold ${mode === m.key ? "bg-white text-ink-primary shadow-sm" : "text-ink-secondary hover:text-ink-primary"}`}>{m.label}</button>)}
        </div>
      </div>
      <div><label htmlFor="ni-comment" className={labelCls}>Comment</label><textarea id="ni-comment" value={comment} onChange={(e) => setComment(e.target.value)} rows={2} className={`${inputCls} !h-auto py-2`} /></div>
    </Drawer>
  );
}
