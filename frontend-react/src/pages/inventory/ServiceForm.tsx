// Service drawer fields (Catalog › Services). Every field the API stores is editable here, and
// serviceBody() sends all of them back, so saving a service never drops warranty, barcode,
// booking visibility or booking rules (Orderry parity A1/A2).
import { useEffect, useState } from "react";
import { api } from "../../api/client";
import { humanize } from "../../lib/humanize";
import { currencySymbol } from "./types";
import CategoryPicker from "../../components/CategoryPicker";
import Switch from "../../components/Switch";
import { laborText } from "../../lib/labor";
import { useMe } from "../../context/Me";
import { INPUT, LABEL, SheetSection } from "../orders/jobSheet";
import EmptyState from "../../components/EmptyState";

const HINT = "block text-label font-normal text-ink-tertiary";
// Resource.kind values; a shop's own resources can add more, and older services may carry free text.
const BASE_KINDS = ["bay", "room", "equipment", "other"];

type Emp = { id: string; name?: string; active?: boolean };

/** The full PUT/POST body for a service: every stored field, so nothing is reset on save. The old
 *  free-text category isn't sent: it follows the category that is picked. */
export function serviceBody(p: any) {
  return {
    name: (p.name || "").trim(), description: p.description || "",
    category_id: p.category_id || null,
    is_labor: !!p.is_labor, unit: (p.unit || "pc").trim() || "pc",
    price: Number(p.price) || 0, cost_price: Number(p.cost_price) || 0,
    duration_min: Math.max(0, Number(p.duration_min) || 0), flat_rate: !!p.flat_rate,
    warranty_days: Math.max(0, Number(p.warranty_days) || 0),
    barcode: (p.barcode || "").trim() || null,
    bookable: p.bookable !== false,
    allowed_employee_ids: Array.isArray(p.allowed_employee_ids) ? p.allowed_employee_ids : [],
    required_resource_types: Array.isArray(p.required_resource_types) ? p.required_resource_types : [],
  };
}

function Line({ title, hint, value, onChange, readOnly }: { title: string; hint?: string; value: boolean; onChange: (v: boolean) => void; readOnly?: boolean }) {
  return (
    <div className="flex items-center justify-between gap-4 py-3">
      <span className="text-sm text-ink-primary">{title}{hint && <span className={HINT}>{hint}</span>}</span>
      {readOnly ? <span className="text-sm text-ink-primary">{value ? "Yes" : "No"}</span> : <Switch on={value} onChange={onChange} label={title} />}
    </div>
  );
}

function Chip({ on, label, onClick }: { on: boolean; label: string; onClick: () => void }) {
  return (
    <button type="button" aria-pressed={on} onClick={onClick}
      className={`hit44 inline-flex h-[30px] items-center rounded-md px-2.5 text-sm transition-colors disabled:cursor-default ${on ? "bg-blue-50 text-primary shadow-[0_0_0_1px_rgb(var(--c-primary-text)/.45)]" : "bg-white text-ink-primary shadow-control hover:bg-slate-50"}`}>
      {label}
    </button>
  );
}

export default function ServiceForm({ p, set, readOnly = false }: { p: any; set: (k: string, v: any) => void; readOnly?: boolean }) {
  const { can } = useMe();
  const seeCost = can("can_view_purchase_price"), seePrice = can("can_view_item_prices") || can("can_create_sales");
  const [emps, setEmps] = useState<Emp[] | null>(null);
  const [empErr, setEmpErr] = useState(false);
  const [kinds, setKinds] = useState<string[]>(BASE_KINDS);
  const [newKind, setNewKind] = useState("");
  useEffect(() => {
    api.get<any>("/staff/employees")
      .then((r) => { const d = r?.items ?? r; setEmps((Array.isArray(d) ? d : []).filter((e: Emp) => e.active !== false)); })
      .catch(() => { setEmps([]); setEmpErr(true); });
    api.get<any>("/resources")
      .then((r) => { const own = (r?.items || []).map((x: any) => x.kind).filter(Boolean); setKinds((k) => Array.from(new Set([...k, ...own]))); })
      .catch(() => { /* the four standard kinds still work */ });
  }, []);

  const allowed: string[] = Array.isArray(p.allowed_employee_ids) ? p.allowed_employee_ids : [];
  const needs: string[] = Array.isArray(p.required_resource_types) ? p.required_resource_types : [];
  const toggle = (k: string, list: string[], v: string) => set(k, list.includes(v) ? list.filter((x) => x !== v) : [...list, v]);
  // one chip per kind, case-insensitively; the service's own spelling wins over a resource's
  const kindList = Array.from(new Map([...kinds, ...needs].map((k) => [k.toLowerCase(), k])).values());
  // an allowed employee who has since left still shows, so the rule isn't silently kept hidden
  const missing = allowed.filter((id) => emps && !emps.some((e) => e.id === id));
  const addKind = () => {
    const k = newKind.trim();
    if (k && !needs.some((x) => x.toLowerCase() === k.toLowerCase())) set("required_resource_types", [...needs, k]);
    setNewKind("");
  };
  // enum-style keys ("bay", "equipment") read as words; anything a person typed shows as typed
  const kindLabel = (k: string) => (/^[a-z_]+$/.test(k) ? humanize(k) : k);

  const chosen = (list: string[], all: string) => <p className="text-sm text-ink-primary">{list.length ? list.join(", ") : all}</p>;
  return (
    <div>
      <div className="grid grid-cols-2 gap-4">
        <div className="col-span-2"><label htmlFor="svc-name" className={LABEL}>Service title <span className="text-rose-500">*</span></label><input id="svc-name" value={p.name || ""} maxLength={200} onChange={(e) => set("name", e.target.value)} className={INPUT} /></div>
        <div className="max-sm:col-span-2"><label htmlFor="svc-cat" className={LABEL}>Category</label><CategoryPicker id="svc-cat" disabled={readOnly} entity="service" value={p.category_id} onChange={(id) => set("category_id", id)} /></div>
        <div className="max-sm:col-span-2"><label htmlFor="svc-dur" className={LABEL}>Standard duration (min)</label><input id="svc-dur" type="number" min={0} value={p.duration_min ?? 60} onChange={(e) => set("duration_min", e.target.value)} className={`${INPUT} tabular-nums`} /></div>
        {seePrice && <div><label htmlFor="svc-price" className={LABEL}>{laborText("Labor price")} ({currencySymbol()})</label><input id="svc-price" type="number" min={0} step="any" value={p.price ?? 0} onChange={(e) => set("price", e.target.value)} className={`${INPUT} tabular-nums`} /></div>}
        {seeCost && <div><label htmlFor="svc-cost" className={LABEL}>Cost ({currencySymbol()})</label><input id="svc-cost" type="number" min={0} step="any" value={p.cost_price ?? 0} onChange={(e) => set("cost_price", e.target.value)} className={`${INPUT} tabular-nums`} /></div>}
        <div className="col-span-2"><label htmlFor="svc-desc" className={LABEL}>Description</label><textarea id="svc-desc" rows={3} value={p.description || ""} onChange={(e) => set("description", e.target.value)} className={INPUT} /></div>
      </div>

      <SheetSection title="Billing">
        <div className="grid grid-cols-2 gap-4 sm:grid-cols-3">
          <div><label htmlFor="svc-unit" className={LABEL}>Unit</label><input id="svc-unit" value={p.unit ?? "pc"} onChange={(e) => set("unit", e.target.value)} maxLength={24} placeholder="pc" className={INPUT} /></div>
          <div><label htmlFor="svc-warranty" className={LABEL}>Warranty (days)</label><input id="svc-warranty" type="number" min={0} value={p.warranty_days ?? 0} onChange={(e) => set("warranty_days", e.target.value)} className={`${INPUT} tabular-nums`} /></div>
          <div className="max-sm:col-span-2"><label htmlFor="svc-barcode" className={LABEL}>Barcode</label><input id="svc-barcode" value={p.barcode || ""} maxLength={100} onChange={(e) => set("barcode", e.target.value)} className={INPUT} /></div>
        </div>
        <div className="mt-3 divide-y divide-[rgb(var(--c-hairline))]">
          <Line readOnly={readOnly} title={laborText("This is a labor operation")} value={!!p.is_labor} onChange={(v) => set("is_labor", v)} />
          {/* 144ax G3 — flat-rate labour: bill the standard duration × the fee as an hourly rate */}
          <Line readOnly={readOnly} title="Flat-rate" hint="Bills booked hours × the price, so the price is the hourly rate." value={!!p.flat_rate} onChange={(v) => set("flat_rate", v)} />
        </div>
      </SheetSection>

      <SheetSection title="Online booking">
        <div className="-mt-3"><Line readOnly={readOnly} title="Show on online booking page" hint="Customers can pick this service when they book online." value={p.bookable !== false} onChange={(v) => set("bookable", v)} /></div>
        <div className="mt-2">
          <span className={LABEL}>Who can perform it</span>
          {!readOnly && <p className="mb-2 text-label text-ink-tertiary">None selected means anyone. Online bookings only offer these people.</p>}
          {emps === null ? <p className="text-sm text-ink-tertiary">Loading team…</p>
            : empErr ? <p className="text-sm text-rose-600">Couldn't load the team. Close and reopen to try again.</p>
            : readOnly ? chosen([...emps.filter((e) => allowed.includes(e.id)).map((e) => e.name || "Unnamed"), ...missing.map(() => "Former team member")], "Anyone")
            : emps.length === 0 && missing.length === 0 ? <EmptyState size="inline" title="No team members yet." />
            : <div className="flex flex-wrap gap-2">
                {emps.map((e) => <Chip key={e.id} on={allowed.includes(e.id)} label={e.name || "Unnamed"} onClick={() => toggle("allowed_employee_ids", allowed, e.id)} />)}
                {missing.map((id) => <Chip key={id} on label="Former team member" onClick={() => toggle("allowed_employee_ids", allowed, id)} />)}
              </div>}
        </div>
        <div className="mt-5">
          <span className={LABEL}>Resources it needs</span>
          {readOnly ? chosen(needs.map(kindLabel), "None") : <div className="flex flex-wrap items-center gap-2">
            {kindList.map((k) => <Chip key={k} on={needs.includes(k)} label={kindLabel(k)} onClick={() => toggle("required_resource_types", needs, k)} />)}
            <input value={newKind} onChange={(e) => setNewKind(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); addKind(); } }}
              onBlur={addKind} placeholder="Add another…" aria-label="Add a resource type" maxLength={40} className="glass-input !h-[30px] w-36 max-sm:!h-11" />
          </div>}
        </div>
      </SheetSection>
    </div>
  );
}
