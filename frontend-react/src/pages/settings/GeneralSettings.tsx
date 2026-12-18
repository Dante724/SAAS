import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import TeklySelect from "../../components/TeklySelect";
import HexTile from "../../components/HexTile";
import { buttonClass } from "../../components/Button";
import { M } from "../../components/Shell";
import CurrencyManager from "../../components/CurrencyManager";
import Switch from "../../components/Switch";
import { getLang, setLang, LANGS } from "../../i18n";
import { api } from "../../api/client";
import { useMe } from "../../context/Me";
import { SenseSettingsSection } from "../../components/sense/Sense";
import { laborText } from "../../lib/labor";
import Button from "../../components/Button";
import { MEDIA_MAX_BYTES, TOO_LARGE_MESSAGE } from "../../lib/media";
import { alertDialog } from "../../lib/dialog";
import { useUnsavedChanges } from "../../lib/unsavedChanges";

/* Settings › General — the shop's profile, one page in sections. Each section ends in its own Save
   (on only while that section has unsaved changes) and sends only its own fields to /staff/company
   (the hub does the call). Leaving with anything unsaved asks first. A live preview shows how
   customers see the shop on paperwork and in texts. */

type Opts = {
  countries: [string, string, string, string, string][];   // iso, name, timezone, currency code, symbol
  timezones: string[];
  currencies: [string, string][];
  docLangs: [string, string][];
  industries: [string, string][];
};

// The fields each section saves. A Save sends only its own section's fields.
const SECTIONS = {
  details: ["name", "company_phone", "company_email", "website", "company_address", "logo_data"],
  region: ["country", "timezone", "currency_code", "currency", "document_language"],
  paperwork: ["company_details", "company_note"],
  industry: ["industry_template"],
  time: ["clock_wo_enabled", "clock_attendance_enabled", "clock_labour_billing"],
  rules: ["prohibit_dup_phone", "prohibit_dup_email", "rounding_enabled", "require_mfa"],
  parts: ["part_arrived_alerts"],
  visibility: ["default_comment_visibility", "default_file_visibility"],
} as const;
type SecKey = keyof typeof SECTIONS;
const SEC_KEYS = Object.keys(SECTIONS) as SecKey[];
const snap = (co: any, keys: readonly string[]) => JSON.stringify(keys.map((k) => co?.[k] ?? null));
const pick = (co: any, keys: readonly string[]) => Object.fromEntries(keys.map((k) => [k, co?.[k]]));
const VIS_KEYS: readonly string[] = SECTIONS.visibility;
const patchOf = (co: any, keys: readonly string[]) =>
  Object.fromEntries(keys.map((k) => [k, VIS_KEYS.includes(k) ? (co?.[k] || "private") : co?.[k]]));

const INDUSTRY_ICON: Record<string, string> = {
  general: "inventory_2", auto: "directions_car", powersports: "bolt", marine: "sailing", mobile_phone: "smartphone",
  computer: "laptop", small_engine: "settings_suggest", tools: "hammer", bike: "pedal_bike", fleet_truck: "local_shipping",
};
const LEGACY: Record<string, string> = { generic: "general", device_repair: "mobile_phone", auto_repair: "auto", tool_repair: "tools", appliance_repair: "general" };

/** One section's Save: main button on the left, on only while the section has unsaved changes.
 *  "Saving…" while it goes, a brief "Saved" after; a refusal shows the server's own sentence. */
type SaveState = { dirty: boolean; state?: "saving" | "saved"; error?: string | null; onSave: () => void };
function SectionSave({ dirty, state, error, onSave }: SaveState) {
  const label = state === "saving" ? "Saving…" : state === "saved" && !dirty ? "Saved" : "Save";
  return (
    <div className="flex flex-wrap items-center gap-3 mt-4 pt-4 border-t border-slate-100">
      <Button variant="primary" onClick={onSave} disabled={!dirty || state === "saving"}>{label}</Button>
      {error && <span role="status" className="text-xs text-rose-600">{error}</span>}
    </div>
  );
}

function Section({ icon, title, hint, save, children }: { icon: string; title: string; hint?: string; save?: SaveState; children: ReactNode }) {
  const hid = useId();
  return (
    <section aria-labelledby={hid} className="bg-white rounded-2xl border border-slate-200/90 shadow-clay-card">
      <div className="flex items-start gap-3 px-5 pt-4 pb-3">
        <span className="w-9 h-9 grid place-items-center flex-shrink-0"><HexTile icon={icon} /></span>
        <div className="min-w-0">
          <h3 id={hid} className="text-sm font-semibold text-ink-primary">{title}</h3>
          {hint && <p className="text-xs text-ink-tertiary">{hint}</p>}
        </div>
      </div>
      <div className="px-5 pb-5">{children}{save && <SectionSave {...save} />}</div>
    </section>
  );
}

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
        <div className="text-[11px] font-semibold text-ink-tertiary">Tekly account ID</div>
        <div className="font-mono text-sm text-ink-primary select-all">{value}</div>
      </div>
      <button type="button" onClick={copy} className={buttonClass("secondary", "sm", "ml-auto")}>
        <M n={copied ? "check" : "content_copy"} c="text-sm" />{copied ? "Copied" : "Copy"}</button>
      <div className="w-full text-[11px] text-ink-tertiary">Tekly support asks for it.</div>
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
  co: any; setCo: (fn: (s: any) => any) => void; saved: { current: any }; onSave: (patch: Record<string, unknown>) => Promise<unknown>; rebuilding: boolean; onRebuild: () => void; opts: Opts;
}) {
  // `saved` lives in the hub so leaving the section and coming back still shows unsaved edits.
  if (saved.current == null) saved.current = co;
  const { me } = useMe();
  const [dragOver, setDragOver] = useState(false);
  const fileRef = useRef<HTMLInputElement>(null);
  // The industry list comes from the server (same registry Industry & assets uses); the static
  // list is only a fallback if that call fails.
  const [tpls, setTpls] = useState<{ key: string; label: string; asset_label?: string; asset_label_plural?: string }[] | null>(null);
  useEffect(() => { api.get<any>("/settings/industry-template").then((r) => setTpls(r.templates || null)).catch(() => setTpls(null)); }, []);
  const industryTiles = tpls?.length
    ? tpls.map((t) => ({ key: t.key, name: t.label, noun: t.asset_label_plural || t.asset_label || "" }))
    : opts.industries.map(([v, l]) => { const [name, noun] = l.split(" — "); return { key: v, name: name.replace(/^Generic$/, "Something else"), noun: noun || "" }; });
  const currentIndustry = LEGACY[co.industry_template] || co.industry_template || "general";
  const dirtyOf = (sec: SecKey) => snap(co, SECTIONS[sec]) !== snap(saved.current, SECTIONS[sec]);
  const set = (k: string, v: any) => setCo((s: any) => ({ ...s, [k]: v }));
  // Closing the tab, a sidebar link or another settings page asks first while anything is unsaved.
  useUnsavedChanges(SEC_KEYS.some(dirtyOf));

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
  // A refusal (say, the home currency once money is recorded) shows as the server's own sentence
  // beside that section's Save, right where it was clicked: no toast, no "Failed:" prefix.
  const [status, setStatus] = useState<Partial<Record<SecKey, "saving" | "saved">>>({});
  const [errors, setErrors] = useState<Partial<Record<SecKey, string | null>>>({});
  async function save(sec: SecKey) {
    const keys = SECTIONS[sec];
    const sent = co;
    setStatus((s) => ({ ...s, [sec]: "saving" })); setErrors((e) => ({ ...e, [sec]: null }));
    try {
      await onSave(patchOf(sent, keys));
      saved.current = { ...saved.current, ...pick(sent, keys) };
      setStatus((s) => ({ ...s, [sec]: "saved" }));
      setTimeout(() => setStatus((s) => (s[sec] === "saved" ? { ...s, [sec]: undefined } : s)), 2000);
    } catch (e: any) {
      setStatus((s) => ({ ...s, [sec]: undefined }));
      setErrors((x) => ({ ...x, [sec]: e?.message || "Your changes weren't saved. Try again." }));
    }
  }
  const saveOf = (sec: SecKey): SaveState => ({ dirty: dirtyOf(sec), state: status[sec], error: errors[sec], onSave: () => void save(sec) });

  // Plain functions (not components), so the rows aren't remounted on every change.
  const sw = (k: string, label: string, hint?: string) => (
    <div className="flex items-center gap-3 py-3 border-t border-slate-100 first:border-0">
      <span className="min-w-0"><span className="block text-sm text-ink-primary">{label}</span>{hint && <span className="block text-xs text-ink-tertiary">{hint}</span>}</span>
      <span className="ml-auto"><Switch label={label} on={!!co?.[k]} onChange={(v) => set(k, v)} /></span>
    </div>
  );

  // Private / Shown to customer, for the defaults on new comments and files.
  const visibility = (k: string, label: string) => {
    const v = co?.[k] === "public" ? "public" : "private";
    return (
      <div className="flex flex-wrap items-center gap-3 py-3 border-t border-slate-100 first:border-0">
        <span className="min-w-0 text-sm text-ink-primary">{label}</span>
        <div role="radiogroup" aria-label={label} className="ml-auto inline-flex rounded-lg bg-slate-100 p-0.5 flex-shrink-0">
          {([["private", "Private", "lock"], ["public", "Shown to customer", "visibility"]] as const).map(([val, text, icon]) => (
            <button key={val} type="button" role="radio" aria-checked={v === val} onClick={() => set(k, val)}
              className={`px-2.5 py-1.5 rounded-md text-xs font-semibold flex items-center gap-1 transition-colors ${v === val ? "bg-white text-ink-primary shadow-sm" : "text-ink-secondary hover:text-ink-primary"}`}>
              <M n={icon} c="text-[14px]" />{text}
            </button>
          ))}
        </div>
      </div>
    );
  };

  const country = opts.countries.find((c) => c[0] === co.country);
  const contact = [co.company_phone, co.company_email, co.website].filter(Boolean);
  const first = (co.name || "Your shop").trim();

  return (
    <div className="max-w-5xl">
      <h2 className="mb-5 text-base font-semibold text-ink-primary">Your shop</h2>

      <div className="grid xl:grid-cols-[minmax(0,1fr)_300px] gap-5 items-start">
        <div className="space-y-5 min-w-0">
          <Section icon="storefront" title="Shop details" save={saveOf("details")}>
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
                {co.logo_data && <button onClick={() => set("logo_data", "")} className="mt-1 text-[11px] font-semibold text-rose-600 hover:underline">Remove logo</button>}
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

          <Section icon="language" title="Region, money and language" save={saveOf("region")}>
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

          <Section icon="description" title="On your paperwork" save={saveOf("paperwork")}>
            <div className="grid gap-4">
              <Field label="Registration or tax ID"><input value={co.company_details || ""} onChange={(e) => set("company_details", e.target.value)} placeholder="EIN 12-3456789" className={inp} /></Field>
              <Field label="Note at the bottom of documents"><textarea value={co.company_note || ""} onChange={(e) => set("company_note", e.target.value)} rows={2} placeholder="90-day warranty on all repairs. Thank you for your business!" className={`${inp} resize-y`} /></Field>
            </div>
          </Section>

          <CurrencyManager />

          <Section icon="handyman" title="What you repair" hint="Sets the app's wording and starter brands. Existing jobs keep theirs." save={saveOf("industry")}>
            <div className="grid grid-cols-2 sm:grid-cols-3 gap-2.5">
              {industryTiles.map(({ key: v, name, noun }) => {
                const on = currentIndustry === v;
                return (
                  <button key={v} type="button" onClick={() => set("industry_template", v)} aria-pressed={on}
                    className={`relative text-left rounded-xl border p-3 transition-colors ${on ? "border-primary bg-primary/5 ring-2 ring-primary/15" : "border-slate-200 hover:border-slate-300 hover:bg-slate-50"}`}>
                    {on && <span className="absolute top-2 right-2 w-5 h-5 rounded-full bg-primary text-white grid place-items-center"><M n="check" c="text-[12px]" /></span>}
                    <span className={`w-8 h-8 rounded-lg grid place-items-center mb-2 ${on ? "bg-primary text-white" : "bg-slate-100 text-ink-secondary"}`}><M n={INDUSTRY_ICON[v] || "inventory_2"} c="text-base" /></span>
                    <span className="block text-xs font-semibold text-ink-primary pr-5">{name}</span>
                    {noun && <span className="block text-[11px] text-ink-tertiary">{noun}</span>}
                  </button>
                );
              })}
            </div>
          </Section>

          <div className="grid md:grid-cols-2 gap-5">
            <Section icon="timer" title="Time tracking" save={saveOf("time")}>
              {sw("clock_wo_enabled", "Job and task timer")}
              {sw("clock_attendance_enabled", "Clock in and out")}
              {sw("clock_labour_billing", "Bill labour from the timer", "Time × the tech's rate")}
            </Section>
            <Section icon="verified_user" title="Rules and security" save={saveOf("rules")}>
              {sw("prohibit_dup_phone", "No duplicate phone numbers")}
              {sw("prohibit_dup_email", "No duplicate emails")}
              {sw("rounding_enabled", "Round invoice totals")}
              {sw("require_mfa", "Two-step sign-in for everyone")}
            </Section>
          </div>

          <Section icon="inventory_2" title="Waiting for parts" save={saveOf("parts")}>
            {sw("part_arrived_alerts", "Part arrived alerts", "Tells the job's technician. Customers aren't messaged.")}
          </Section>

          {(me?.is_shop_owner || me?.is_owner) && <SenseSettingsSection />}
          <Section icon="chat" title="Comments and files on jobs" hint="How new ones start. Each can still be switched." save={saveOf("visibility")}>
            {visibility("default_comment_visibility", "New comments")}
            {visibility("default_file_visibility", "New files and photos")}
          </Section>

          <div className="flex items-start gap-3 rounded-2xl border border-slate-200/90 bg-white px-5 py-4">
            <span className="w-9 h-9 rounded-xl bg-slate-100 text-ink-secondary grid place-items-center flex-shrink-0"><M n="refresh" c="text-lg" /></span>
            <div className="min-w-0">
              <div className="text-sm text-ink-primary">Recalculate balances</div>
              <div className="text-xs text-ink-tertiary">Rebuilds customer and supplier balances from history.</div>
              <button onClick={onRebuild} disabled={rebuilding} className={buttonClass("secondary", "md", "mt-3")}>{rebuilding ? "Working…" : "Recalculate"}</button>
            </div>
          </div>
        </div>

        {/* Live preview */}
        <aside className="xl:sticky xl:top-4 space-y-3" aria-label="Preview">
          <div className="text-[11px] font-semibold text-ink-tertiary px-1">How customers see you</div>
          <div className="bg-white rounded-2xl border border-slate-200/90 shadow-clay-card overflow-hidden">
            <div className="h-1.5 bg-primary" />
            <div className="p-4">
              <div className="flex items-start gap-3">
                <span className="w-11 h-11 rounded-xl bg-slate-50 border border-slate-100 grid place-items-center overflow-hidden flex-shrink-0">
                  {co.logo_data ? <img src={co.logo_data} alt="" className="w-full h-full object-contain" /> : <span className="text-sm font-semibold text-ink-secondary">{first.slice(0, 1).toUpperCase()}</span>}
                </span>
                <div className="min-w-0">
                  <div className="text-sm font-semibold text-ink-primary truncate">{first}</div>
                  {co.company_address && <div className="text-[11px] text-ink-tertiary leading-snug">{co.company_address}</div>}
                </div>
                <span className="ml-auto text-[11px] font-semibold text-ink-tertiary ">INVOICE</span>
              </div>
              {contact.length > 0 && <div className="mt-2 text-[11px] text-ink-secondary leading-relaxed break-words">{contact.join(" · ")}</div>}
              {co.company_details && <div className="text-[11px] text-ink-tertiary">{co.company_details}</div>}
              <div className="mt-3 border-t border-dashed border-slate-200 pt-3 space-y-1.5 text-[11px]">
                <div className="flex justify-between text-ink-secondary"><span>Screen replacement</span><span>{co.currency || "$"}189.00</span></div>
                <div className="flex justify-between text-ink-secondary"><span>{laborText("Labour")}</span><span>{co.currency || "$"}40.00</span></div>
                <div className="flex justify-between font-semibold text-ink-primary pt-1"><span>Total</span><span>{co.currency || "$"}229.00</span></div>
              </div>
              {co.company_note && <div className="mt-3 text-[11px] text-ink-tertiary italic leading-snug">{co.company_note}</div>}
            </div>
          </div>
          <div className="flex items-end gap-2">
            <span className="w-7 h-7 rounded-full bg-slate-100 grid place-items-center flex-shrink-0 text-ink-secondary"><M n="smartphone" c="text-[13px]" /></span>
            <div className="bg-white border border-slate-200/90 rounded-2xl rounded-bl-md px-3 py-2 text-[12px] text-ink-primary leading-snug shadow-clay-card">
              {first}: Hi Sam, your repair is ready for pickup. Total {co.currency || "$"}229.00.
            </div>
          </div>
          <div className="flex flex-wrap gap-1.5 px-1">
            {country && <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-md bg-slate-100 text-[11px] text-ink-secondary"><M n="public" c="text-[12px]" />{country[1]}</span>}
            {co.timezone && <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-md bg-slate-100 text-[11px] text-ink-secondary"><M n="public" c="text-[12px]" />{co.timezone.replace(/_/g, " ")}</span>}
            {co.currency_code && <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-md bg-slate-100 text-[11px] text-ink-secondary"><M n="payments" c="text-[12px]" />{co.currency_code}</span>}
          </div>
        </aside>
      </div>
    </div>
  );
}
