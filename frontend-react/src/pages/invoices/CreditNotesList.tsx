import { useState } from "react";
import { M } from "../../components/Shell";
import Pager from "../../components/Pager";
import { useDebounced, useServerPage } from "../../hooks/useServerPage";
import { openAuthedDoc } from "../../api/client";
import { alertDialog } from "../../lib/dialog";
import { humanize } from "../../lib/humanize";
import { useMe } from "../../context/Me";
import CreditNoteDrawer, { type CreditNote } from "./CreditNoteDrawer";
import { StatusPill, btnPrimary, cash, fmtDate, inputCls } from "./billing";
import { useClientSort } from "../../components/Table";
import DataTable, { useColumnPrefs, type ColumnDef } from "../../components/DataTable";

/* Credit notes list (Invoices page tab). Server-paged, filter by status, search by number,
   client or invoice. */

const FILTERS = [{ key: "", label: "All" }, { key: "draft", label: "Drafts" }, { key: "issued", label: "Issued" }, { key: "canceled", label: "Canceled" }];

export default function CreditNotesList() {
  const { can } = useMe();
  const [status, setStatus] = useState("");
  const [q, setQ] = useState("");
  const search = useDebounced(q);
  const p = useServerPage<CreditNote>("/finance/credit-notes", { status, search }, { pageSize: 50 });
  const [open, setOpen] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const { sort: cnSort, onSort: cnOnSort, sorted: cnSorted } = useClientSort<CreditNote>();
  const cnGetter = (c: CreditNote, f: string): unknown => {
    switch (f) { case "number": return c.number; case "client": return c.client_name; case "invoice": return c.invoice_number; case "date": return c.issued_at || c.created_at; case "status": return c.status; case "total": return c.total; default: return null; }
  };
  const rows = p.rows ? cnSorted(p.rows, cnGetter) : p.rows;
  const CN_COLS: ColumnDef<CreditNote>[] = [
    { key: "number", label: "Number", sortField: "number", width: 120, render: (c) => <span className="tabular-nums font-semibold text-primary">{c.number || <span className="font-sans font-semibold text-ink-tertiary">Draft</span>}</span> },
    { key: "client", label: "Customer", sortField: "client", width: 180, render: (c) => <span className="font-semibold text-ink-primary">{c.client_name || "—"}</span> },
    { key: "invoice", label: "Invoice", sortField: "invoice", width: 140, render: (c) => <span className="tabular-nums text-ink-tertiary">{c.invoice_number || <span className="font-sans">Standalone</span>}</span> },
    { key: "date", label: "Date", sortField: "date", width: 120, render: (c) => <span className="whitespace-nowrap tabular-nums">{fmtDate(c.issued_at || c.created_at)}</span> },
    { key: "status", label: "Status", sortField: "status", width: 100, render: (c) => <StatusPill status={c.status} label={humanize(c.status)} /> },
    { key: "total", label: "Total", sortField: "total", num: true, width: 110, render: (c) => <span className={`tabular-nums font-semibold ${c.status === "canceled" ? "text-ink-tertiary line-through" : "text-ink-primary"}`}>{cash(c.total)}</span> },
    { key: "pdf", label: "", width: 50, resizable: false, draggable: false, render: (c) => (
      <span onClick={(e) => e.stopPropagation()}>
        <button aria-label={`PDF of ${c.number || "draft"}`} title="PDF" onClick={() => openAuthedDoc(`/print/credit-notes/${c.id}`).catch(() => alertDialog("Could not open the PDF"))} className="p-1.5 rounded-lg text-ink-tertiary hover:text-primary hover:bg-slate-100"><M n="print" c="text-base" /></button>
      </span>
    ) },
  ];
  const cnPrefs = useColumnPrefs("credit-notes", CN_COLS);
  return (
    <>
      <div className="flex flex-wrap items-center gap-2">
        {can("can_create_credit_notes") && <button onClick={() => setCreating(true)} className={btnPrimary}><M n="add" c="text-sm" />New credit note</button>}
        <div className="flex gap-1 rounded-xl bg-slate-100 p-1" role="tablist" aria-label="Credit note status">
          {FILTERS.map((f) => <button key={f.key} role="tab" aria-selected={status === f.key} onClick={() => setStatus(f.key)}
            className={`px-3 py-1.5 rounded-lg text-xs font-semibold ${status === f.key ? "bg-white text-ink-primary shadow-sm" : "text-ink-secondary hover:text-ink-primary"}`}>{f.label}</button>)}
        </div>
        <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search number, customer, invoice" aria-label="Search credit notes"
          className={`${inputCls} basis-full sm:basis-auto sm:!w-auto flex-1 min-w-[180px] sm:max-w-xs`} />
      </div>
      <div className="bg-white rounded-2xl border border-slate-200/90 overflow-hidden mt-3">
        {/* Phones: one card per credit note instead of the table. */}
        <ul className="sm:hidden divide-y divide-slate-100" aria-label="Credit notes">
          {!rows && !p.err && <li className="p-4 text-xs text-ink-tertiary">Loading credit notes...</li>}
          {p.err && <li className="p-4 text-xs text-rose-600">{p.err}</li>}
          {rows?.length === 0 && <li className="p-4 text-xs text-ink-tertiary">{status || search ? "No credit notes match." : "No credit notes yet. Create one from an invoice, or here for a customer's goodwill credit."}</li>}
          {rows?.map((c) => (
            <li key={c.id}><button onClick={() => setOpen(c.id)} className="w-full text-left px-4 py-3 flex flex-col gap-1 hover:bg-slate-50/80">
              <span className="flex items-center gap-2">
                <span className="tabular-nums font-semibold text-primary text-xs">{c.number || <span className="font-sans text-ink-tertiary">Draft</span>}</span>
                <StatusPill status={c.status} label={humanize(c.status)} />
                <span className="ml-auto text-xs text-ink-tertiary">{fmtDate(c.issued_at || c.created_at)}</span>
              </span>
              <span className="flex items-baseline gap-2">
                <span className="text-[13px] font-semibold text-ink-primary truncate">{c.client_name || "—"}</span>
                <span className={`ml-auto text-sm font-semibold tabular-nums ${c.status === "canceled" ? "line-through text-ink-tertiary" : "text-ink-primary"}`}>{cash(c.total)}</span>
              </span>
              <span className="text-xs text-ink-tertiary truncate">{c.invoice_number ? <>Invoice <span className="tabular-nums">{c.invoice_number}</span></> : "Standalone credit"}</span>
            </button></li>
          ))}
        </ul>
        <div className="hidden sm:block">
          {!rows ? (
            <div className="p-6 text-xs text-ink-tertiary">{p.err ? <span className="text-rose-600">{p.err}</span> : "Loading credit notes..."}</div>
          ) : (
            <DataTable
              columns={cnPrefs.columns}
              columnWidths={cnPrefs.columnWidths}
              onResize={cnPrefs.onResize}
              onReorder={cnPrefs.onReorder}
              rows={rows}
              rowKey={(c) => c.id}
              sort={cnSort}
              onSort={cnOnSort}
              onRowClick={(c) => setOpen(c.id)}
              emptyState={<div className="py-6 px-4 text-ink-tertiary">{status || search ? "No credit notes match." : "No credit notes yet. Create one from an invoice, or here for a customer's goodwill credit."}</div>}
            />
          )}
        </div>
        {rows && rows.length > 0 && <Pager total={p.total} page={p.page} pageSize={p.pageSize} onPage={p.setPage} noun="credit notes" />}
      </div>
      {open && <CreditNoteDrawer id={open} onClose={() => setOpen(null)} onChanged={p.reload} />}
      {creating && <CreditNoteDrawer onClose={() => setCreating(false)} onChanged={p.reload} />}
    </>
  );
}

/* A client's credit notes, for the client drawer's money tab. */
export function ClientCreditNotes({ clientId }: { clientId: string }) {
  const { can } = useMe();
  const p = useServerPage<CreditNote>("/finance/credit-notes", { client_id: clientId }, { pageSize: 20, enabled: can("can_view_credit_notes") });
  const [open, setOpen] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  if (!can("can_view_credit_notes")) return null;
  const issued = (p.rows || []).filter((c) => c.status === "issued").reduce((s, c) => s + (c.total || 0), 0);
  return (
    <section aria-label="Credit notes" className="space-y-2">
      <div className="flex items-center justify-between">
        <div className="text-xs font-semibold text-ink-secondary">Credit notes{p.rows && p.rows.length > 0 ? ` · ${cash(issued)} issued` : ""}</div>
        {can("can_create_credit_notes") && <button onClick={() => setCreating(true)} className="inline-flex items-center gap-1 h-8 px-3 rounded-xl bg-white border border-slate-200 text-xs font-semibold text-primary hover:bg-slate-50"><M n="add" c="text-sm" />Credit note</button>}
      </div>
      {p.err ? <div className="text-xs text-rose-600">{p.err}</div>
        : !p.rows ? <div className="text-xs text-ink-tertiary">Loading...</div>
        : p.rows.length === 0 ? <div className="text-xs text-ink-tertiary">No credit notes for this customer.</div>
        : p.rows.map((c) => (
          <button key={c.id} onClick={() => setOpen(c.id)} className="w-full bg-white rounded-xl border border-slate-200/90 p-3 flex items-center gap-2 text-left hover:border-slate-300 hover:bg-slate-50/60">
            <span className="tabular-nums font-semibold text-primary text-xs">{c.number || "Draft"}</span>
            <span className="text-xs text-ink-secondary truncate">{c.invoice_number ? `Invoice ${c.invoice_number}` : "Customer credit"}{c.reason ? ` · ${c.reason}` : ""}</span>
            <span className="flex-1" />
            <StatusPill status={c.status} label={humanize(c.status)} />
            <span className={`text-xs font-semibold tabular-nums ${c.status === "canceled" ? "line-through text-ink-tertiary" : "text-ink-primary"}`}>{cash(c.total)}</span>
          </button>
        ))}
      {open && <CreditNoteDrawer id={open} onClose={() => setOpen(null)} onChanged={p.reload} />}
      {creating && <CreditNoteDrawer clientId={clientId} onClose={() => setCreating(false)} onChanged={p.reload} />}
    </section>
  );
}
