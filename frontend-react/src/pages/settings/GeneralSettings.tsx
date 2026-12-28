import { useRef, useState, type ReactNode } from "react";
import TeklySelect from "../../components/TeklySelect";
import { buttonClass } from "../../components/Button";
import { M } from "../../components/Shell";
import { getLang, setLang, LANGS } from "../../i18n";
import { useMe } from "../../context/Me";
import { SenseSettingsSection } from "../../components/sense/Sense";
import { laborText } from "../../lib/labor";
import { money } from "../orders/types";
import { MEDIA_MAX_BYTES, TOO_LARGE_MESSAGE } from "../../lib/media";
import { alertDialog } from "../../lib/dialog";
import { Section, useCompanySections, type CompanyProps } from "./companySections";

/* Settings › General: who the shop is and how customers see it. Settings about jobs, staff, money
   and the trade are on Job defaults, Team & roles, Finance & numbering and Industry & assets. A live
   preview shows how customers see the shop on paperwork and in texts. */

type Opts = {
  countries: [string, string, string, string, string][];   // iso, name, timezone, currency code, symbol
  timezones: string[];
  currencies: [string, string][];
  docLangs: [string, string][];
};

const inp = "glass-input w-full rounded-xl px-3 py-2 text-sm text-ink-primary placeholder:text-ink-tertiary";
/** The shop's Tekly account ID: read-only, with a copy button. Tekly support asks for it. */
function AccountId({ value }: { value: string }) {
  const [copied, setCopied] = useState(false);
  async function copy() {
    try { await navigator.clipboard.writeText(value); setCopied(true); setTimeout(() => setCopied(false), 1500); } catch { /* clipboard blocked: the ID is still selectable */ }
  }
  return (
    <div className="mt-5 pt-4 border-t border-slate-100 flex flex-wrap items-center gap-3">
      <div className="min-w-0">
        <div className="text-xs font-semibold text-ink-tertiary">Tekly account ID</div>
        <div className="font-mono text-sm text-ink-primary select-all">{value}</div>
      </div>
      <button type="button" onClick={copy} className={buttonClass("secondary", "sm", "ml-auto")}>
        <M n={copied ? "check" : "content_copy"} c="text-sm" />{copied ? "Copied" : "Copy"}</button>
      <div className="w-full text-xs text-ink-tertiary">Tekly support asks for it.</div>
    </div>
  );
}

function Field({ label, hint, children, wide }: { label: string; hint?: string; children: ReactNode; wide?: boolean }) {
  return (
    <label className={`block ${wide ? "sm:col-span-2" : ""}`}>
      <span className="block text-sm font-medium text-ink-primary mb-1.5">{label}</span>
      {children}
      {hint && <span className="block text-xs text-ink-tertiary mt-1">{hint}</span>}
    </label>
  );
}

export default function GeneralSettings({ co, setCo, saved, onSave, rebuilding, onRebuild, opts }: {
  rebuilding: boolean; onRebuild: () => void; opts: Opts;
} & CompanyProps) {
  const { set, saveOf, sw } = useCompanySections({ co, setCo, saved, onSave });
  const { me } = useMe();
  const [dragOver, setDragOver] = useState(false);
  const fileRef = useRef<HTMLInputElement>(null);

  function readLogo(f?: File | null) {
    if (!f || !f.type.startsWith("image/")) return;
    if (f.size > MEDIA_MAX_BYTES) { void alertDialog(TOO_LARGE_MESSAGE, "Logo too large"); return; }   // the server's 413, said first
    const r = new FileReader(); r.onload = () => set("logo_data", r.result as string); r.readAsDataURL(f);
  }
  const pickCountry = (iso: string) => {
    const m = opts.countries.find((c) => c[0] === iso);
    setCo((s: any) => ({ ...s, country: iso, ...(m ? { timezone: m[2], currency_code: m[3], currency: m[4] } : {}) }));
  };
  const pickCurrency = (code: string) => {
    const c = opts.currencies.find((x) => x[0] === code);
    setCo((s: any) => ({ ...s, currency_code: code, ...(c ? { currency: c[1] } : {}) }));
  };
  const country = opts.countries.find((c) => c[0] === co.country);
  const contact = [co.company_phone, co.company_email, co.website].filter(Boolean);
  const first = (co.name || "Your shop").trim();

  return (
    <div>
      <h2 className="mb-5 text-base font-semibold text-ink-primary">Your shop</h2>

      <div className="grid xl:grid-cols-[minmax(0,1fr)_300px] gap-5 items-start">
        <div className="space-y-5 min-w-0">
          <Section title="Shop details" save={saveOf("details")}>
            <div className="flex items-center gap-4 mb-5">
              <button type="button" onClick={() => fileRef.current?.click()}
                onDragOver={(e) => { e.preventDefault(); setDragOver(true); }} onDragLeave={() => setDragOver(false)}
                onDrop={(e) => { e.preventDefault(); setDragOver(false); readLogo(e.dataTransfer.files?.[0]); }}
                aria-label={co.logo_data ? "Change logo" : "Add logo"}
                className={`w-20 h-20 rounded-2xl border-2 border-dashed grid place-items-center overflow-hidden flex-shrink-0 transition-colors ${dragOver ? "border-primary bg-primary/5" : co.logo_data ? "border-transparent bg-slate-50" : "border-slate-300 bg-slate-50 hover:border-primary/60"}`}>
                {co.logo_data ? <img src={co.logo_data} alt="Shop logo" className="w-full h-full object-contain" /> : <M n="upload" c="text-xl text-ink-tertiary" />}
              </button>
              <input ref={fileRef} type="file" accept="image/*" onChange={(e) => readLogo(e.target.files?.[0])} className="hidden" />
              <div className="min-w-0">
                <div className="text-sm text-ink-primary">{co.logo_data ? "Your logo" : "Add your logo"}</div>
                <div className="text-xs text-ink-tertiary">A square PNG looks best.</div>
                {co.logo_data && <button onClick={() => set("logo_data", "")} className="mt-1 text-xs font-semibold text-rose-600 hover:underline">Remove logo</button>}
              </div>
            </div>
            <div className="grid sm:grid-cols-2 gap-4">
              <Field label="Shop name" wide><input value={co.name || ""} onChange={(e) => set("name", e.target.value)} placeholder="Fix-it Pro Repairs" className={`${inp} text-base font-medium`} /></Field>
              <Field label="Phone"><input value={co.company_phone || ""} onChange={(e) => set("company_phone", e.target.value)} placeholder="(555) 010-2030" className={inp} /></Field>
              <Field label="Email"><input type="email" value={co.company_email || ""} onChange={(e) => set("company_email", e.target.value)} placeholder="hello@yourshop.com" className={inp} /></Field>
              <Field label="Website"><input value={co.website || ""} onChange={(e) => set("website", e.target.value)} placeholder="yourshop.com" className={inp} /></Field>
              <Field label="Address"><input value={co.company_address || ""} onChange={(e) => set("company_address", e.target.value)} placeholder="123 Main St, Austin, TX" className={inp} /></Field>
            </div>
            {co.account_id && <AccountId value={co.account_id} />}
          </Section>

          <Section title="Region, money and language" save={saveOf("region")}>
            <div className="grid sm:grid-cols-2 gap-4">
              <Field label="Country">
                <TeklySelect value={co.country || ""} onChange={(e) => pickCountry(e.target.value)} className={inp}>
                  <option value="">Choose a country</option>{opts.countries.map((c) => <option key={c[0]} value={c[0]}>{c[1]}</option>)}
                </TeklySelect>
              </Field>
              <Field label="Time zone">
                <TeklySelect value={co.timezone || ""} onChange={(e) => set("timezone", e.target.value)} className={inp}>
                  <option value="">Choose a time zone</option>{opts.timezones.map((t) => <option key={t} value={t}>{t.replace(/_/g, " ")}</option>)}
                </TeklySelect>
              </Field>
              <Field label="Currency">
                <TeklySelect value={co.currency_code || ""} onChange={(e) => pickCurrency(e.target.value)} className={inp}>
                  <option value="">Choose a currency</option>{opts.currencies.map(([c, s]) => <option key={c} value={c}>{c} ({s})</option>)}
                </TeklySelect>
              </Field>
              <Field label="Currency symbol"><input value={co.currency || ""} onChange={(e) => set("currency", e.target.value)} className={inp} /></Field>
              <Field label="Language on printed documents">
                <TeklySelect value={co.document_language || "en"} onChange={(e) => set("document_language", e.target.value)} className={inp}>
                  {opts.docLangs.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
                </TeklySelect>
              </Field>
              <Field label="My language in the app" hint="Only for you. Saves right away.">
                <TeklySelect value={getLang()} onChange={(e) => setLang(e.target.value as any)} className={inp}>
                  {LANGS.map((l) => <option key={l.code} value={l.code}>{l.label}</option>)}
                </TeklySelect>
              </Field>
            </div>
          </Section>

          <Section title="On your paperwork" save={saveOf("paperwork")}>
            <div className="grid gap-4">
              <Field label="Registration or tax ID"><input value={co.company_details || ""} onChange={(e) => set("company_details", e.target.value)} placeholder="EIN 12-3456789" className={inp} /></Field>
              <Field label="Note at the bottom of documents"><textarea value={co.company_note || ""} onChange={(e) => set("company_note", e.target.value)} rows={2} placeholder="90-day warranty on all repairs. Thank you for your business!" className={`${inp} resize-y`} /></Field>
            </div>
          </Section>

          <Section title="Duplicate contacts" save={saveOf("duplicates")}>
            {sw("prohibit_dup_phone", "No duplicate phone numbers")}
            {sw("prohibit_dup_email", "No duplicate emails")}
          </Section>

          {(me?.is_shop_owner || me?.is_owner) && <SenseSettingsSection />}

          <div className="flex items-start gap-3 rounded-2xl border border-slate-200/90 bg-white px-5 py-4">
            <div className="min-w-0">
              <div className="text-sm text-ink-primary">Recalculate balances</div>
              <div className="text-xs text-ink-tertiary">Rebuilds customer and supplier balances from history.</div>
              <button onClick={onRebuild} disabled={rebuilding} className={buttonClass("secondary", "md", "mt-3")}>{rebuilding ? "Working…" : "Recalculate"}</button>
            </div>
          </div>
        </div>

        {/* Live preview */}
        <aside className="xl:sticky xl:top-4 space-y-3" aria-label="Preview">
          <div className="text-xs font-semibold text-ink-tertiary px-1">How customers see you</div>
          <div className="bg-white rounded-2xl border border-slate-200/90 shadow-clay-card overflow-hidden">
            <div className="h-1.5 bg-primary" />
            <div className="p-4">
              <div className="flex items-start gap-3">
                <span className="w-11 h-11 rounded-xl bg-slate-50 border border-slate-100 grid place-items-center overflow-hidden flex-shrink-0">
                  {co.logo_data ? <img src={co.logo_data} alt="" className="w-full h-full object-contain" /> : <span className="text-sm font-semibold text-ink-secondary">{first.slice(0, 1).toUpperCase()}</span>}
                </span>
                <div className="min-w-0">
                  <div className="text-sm font-semibold text-ink-primary truncate">{first}</div>
                  {co.company_address && <div className="text-xs text-ink-tertiary leading-snug">{co.company_address}</div>}
                </div>
                <span className="ml-auto text-xs font-semibold text-ink-tertiary">Invoice</span>
              </div>
              {contact.length > 0 && <div className="mt-2 text-xs text-ink-secondary leading-relaxed break-words">{contact.join(" · ")}</div>}
              {co.company_details && <div className="text-xs text-ink-tertiary">{co.company_details}</div>}
              <div className="mt-3 border-t border-dashed border-slate-200 pt-3 space-y-1.5 text-xs">
                <div className="flex justify-between text-ink-secondary"><span>Screen replacement</span><span>{money(189, co.currency || undefined)}</span></div>
                <div className="flex justify-between text-ink-secondary"><span>{laborText("Labour")}</span><span>{money(40, co.currency || undefined)}</span></div>
                <div className="flex justify-between font-semibold text-ink-primary pt-1"><span>Total</span><span>{money(229, co.currency || undefined)}</span></div>
              </div>
              {co.company_note && <div className="mt-3 text-xs text-ink-tertiary italic leading-snug">{co.company_note}</div>}
            </div>
          </div>
          <div className="flex items-end gap-2">
            <span className="w-7 h-7 rounded-full bg-slate-100 grid place-items-center flex-shrink-0 text-ink-secondary"><M n="smartphone" c="text-sm" /></span>
            <div className="bg-white border border-slate-200/90 rounded-2xl rounded-bl-md px-3 py-2 text-[12px] text-ink-primary leading-snug shadow-clay-card">
              {first}: Hi Sam, your repair is ready for pickup. Total {money(229, co.currency || undefined)}.
            </div>
          </div>
          <div className="flex flex-wrap gap-1.5 px-1">
            {country && <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-md bg-slate-100 text-xs text-ink-secondary"><M n="public" c="text-[12px]" />{country[1]}</span>}
            {co.timezone && <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-md bg-slate-100 text-xs text-ink-secondary"><M n="public" c="text-[12px]" />{co.timezone.replace(/_/g, " ")}</span>}
            {co.currency_code && <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-md bg-slate-100 text-xs text-ink-secondary"><M n="payments" c="text-[12px]" />{co.currency_code}</span>}
          </div>
        </aside>
      </div>
    </div>
  );
}
