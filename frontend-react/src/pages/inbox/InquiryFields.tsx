// The inquiry form body, shared by "New inquiry" and the inquiry drawer: contact, channel,
// type, the device (brand / model / serial or IMEI), what they asked for, and the shop's own
// custom fields (Settings → Forms → Inquiry).
import { useRef, type ReactNode } from "react";
import CustomFields from "../../components/CustomFields";
import TeklySelect from "../../components/TeklySelect";
import { CHANNELS, type Lead, type LeadType } from "./inquiries";
import { useAssets } from "../../hooks/useAssets";
import { example, fieldName } from "../../lib/itemForm";
import { useTerminology } from "../../lib/useTerminology";

// The work order form's rows: a section name on the left, its fields on the right, one thin line between.
const lbl = "mb-1.5 block text-label font-medium text-ink-secondary";
const fld = "glass-input block w-full text-ink-primary";
function Part({ title, children }: { title: string; children: ReactNode }) {
  return (
    <div><section aria-label={title} className="grid gap-x-6 sm:grid-cols-[132px_minmax(0,1fr)]">
      <h3 className="text-base font-semibold leading-[34px] text-ink-primary max-sm:mb-3 max-sm:leading-6">{title}</h3>
      <div className="min-w-0 space-y-3.5">{children}</div>
    </section></div>
  );
}

export default function InquiryFields({ value, onChange, types, creating, showSla }: {
  value: Lead & { sla_minutes?: number }; onChange: (v: Lead & { sla_minutes?: number }) => void;
  types: LeadType[]; creating: boolean; showSla?: boolean;
}) {
  const assets = useAssets();
  const term = useTerminology(), form = term.form;
  // Without items the shop isn't asked for one, but an inquiry that names one keeps showing it.
  const had = useRef(false);
  had.current ||= !!(value.device_brand || value.device_model || value.serial);
  const set = (k: string, v: any) => onChange({ ...value, [k]: v });
  const active = types.filter((t) => t.active || t.id === value.lead_type_id);
  const picked = types.find((t) => t.id === value.lead_type_id);
  return (
    <div className="form-sheet"><div className="flat-sheet">
      <Part title="Customer">
      <div><label htmlFor="inq-name" className={lbl}>Name <span className="text-rose-500">*</span></label>
        <input id="inq-name" autoFocus={creating} value={value.name || ""} onChange={(e) => set("name", e.target.value)} className={`${fld}`} /></div>
      <div className="grid grid-cols-2 gap-x-4 gap-y-3.5">
        <div><label htmlFor="inq-phone" className={lbl}>Phone</label><input id="inq-phone" value={value.phone || ""} onChange={(e) => set("phone", e.target.value)} className={`${fld} tabular-nums`} /></div>
        <div><label htmlFor="inq-email" className={lbl}>Email</label><input id="inq-email" type="email" value={value.email || ""} onChange={(e) => set("email", e.target.value)} className={fld} /></div>
      </div>
      </Part>
      <Part title="Inquiry">
      <div className="grid grid-cols-2 gap-x-4 gap-y-3.5">
        <div><label htmlFor="inq-type" className={lbl}>Type</label>
          <TeklySelect id="inq-type" value={value.lead_type_id || ""} onChange={(e) => set("lead_type_id", e.target.value || null)} className={`${fld} appearance-none`}>
            <option value="">No type</option>
            {active.map((t) => <option key={t.id} value={t.id}>{t.name}</option>)}
          </TeklySelect></div>
        <div><label htmlFor="inq-channel" className={lbl}>Channel</label>
          <TeklySelect id="inq-channel" value={value.source || "phone"} onChange={(e) => set("source", e.target.value)} className={`${fld} appearance-none`}>
            {CHANNELS.map(([k, v]) => <option key={k} value={k}>{v}</option>)}
          </TeklySelect></div>
      </div>
      {showSla && (picked
        ? <p className="text-label text-ink-tertiary">Respond within {picked.sla_minutes >= 120 ? `${Math.round(picked.sla_minutes / 60)} hours` : `${picked.sla_minutes} minutes`} (set by the {picked.name} type).</p>
        : <div className="w-1/2 pr-1.5"><label htmlFor="inq-sla" className={lbl}>Respond within (minutes)</label>
            <input id="inq-sla" type="number" min={1} value={value.sla_minutes ?? 60} onChange={(e) => set("sla_minutes", e.target.value)} className={`${fld} tabular-nums`} /></div>)}
      <div><label htmlFor="inq-text" className={lbl}>What they asked for</label>
        <textarea id="inq-text" value={value.inquiry || ""} onChange={(e) => set("inquiry", e.target.value)} className={`${fld} !h-24 resize-none py-2`} placeholder="What is the customer asking about?" /></div>
      </Part>
      {(assets || had.current) && <Part title={form ? term.asset : "Device"}>
        <div className="grid grid-cols-2 gap-x-4 gap-y-3.5">
          <div><label htmlFor="inq-brand" className={lbl}>{fieldName(form, "brand", "Brand")}</label><input id="inq-brand" value={value.device_brand || ""} onChange={(e) => set("device_brand", e.target.value)} placeholder={example(form, "brand", "Apple")} className={fld} /></div>
          <div><label htmlFor="inq-model" className={lbl}>{fieldName(form, "model", "Model")}</label><input id="inq-model" value={value.device_model || ""} onChange={(e) => set("device_model", e.target.value)} placeholder={example(form, "model", "iPhone 14")} className={fld} /></div>
        </div>
        {(!term.identifier.own || value.serial) && <div><label htmlFor="inq-serial" className={lbl}>{term.identifier.own ? `${term.asset} number` : form ? "Serial number" : "Serial number or IMEI"}</label><input id="inq-serial" value={value.serial || ""} onChange={(e) => set("serial", e.target.value)} className={`${fld} tabular-nums`} /></div>}
      </Part>}
      <CustomFields entity="lead" value={value.custom_data || {}} onChange={(v) => set("custom_data", v)} creating={creating} />
    </div></div>
  );
}
