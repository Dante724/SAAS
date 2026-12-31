import { useId, useState, type ReactNode } from "react";
import Button from "../../components/Button";
import { Select } from "../../components/Field";
import Switch from "../../components/Switch";
import { M } from "../../components/Shell";

/* The company record (GET/PUT /staff/company) is edited on several settings pages. Each section
   ends in its own Save (on only while that section has unsaved changes) and sends only its own
   fields; the hub does the call. */

// The fields each section saves.
const SECTIONS = {
  // General
  details: ["name", "company_phone", "company_email", "website", "company_address", "logo_data"],
  region: ["country", "timezone", "currency_code", "currency", "document_language"],
  paperwork: ["company_details", "company_note"],
  duplicates: ["prohibit_dup_phone", "prohibit_dup_email"],
  // Industry & assets
  industry: ["industry_template"],
  // Finance & numbering
  rounding: ["rounding_enabled"],
  // Team & roles
  attendance: ["clock_attendance_enabled"],
  twoStep: ["require_mfa"],
  // Job defaults
  time: ["clock_wo_enabled", "clock_job_switch", "clock_max_jobs", "clock_labour_billing"],
  parts: ["part_arrived_alerts"],
  visibility: ["default_comment_visibility", "default_file_visibility"],
  tasks: ["require_checklist_done_default"],
} as const;
export const JOB_SWITCH = [
  ["pause", "Pause the previous job", "One job runs at a time."],
  ["several", "Run several at once", "Time is split evenly between the jobs."],
  ["ask", "Ask each time", "They pick: pause the first, or run both."],
] as const;
type SecKey = keyof typeof SECTIONS;
const snap = (co: any, keys: readonly string[]) => JSON.stringify(keys.map((k) => co?.[k] ?? null));
const pick = (co: any, keys: readonly string[]) => Object.fromEntries(keys.map((k) => [k, co?.[k]]));
const VIS_KEYS: readonly string[] = SECTIONS.visibility;
const patchOf = (co: any, keys: readonly string[]) =>
  Object.fromEntries(keys.map((k) => [k, VIS_KEYS.includes(k) ? (co?.[k] || "private") : co?.[k]]));

/** One section's Save: main button on the left, on only while the section has unsaved changes.
 *  "Saving…" while it goes, a brief "Saved" after; a refusal shows the server's own sentence. */
export type SaveState = { dirty: boolean; state?: "saving" | "saved"; error?: string | null; onSave: () => void };
function SectionSave({ dirty, state, error, onSave }: SaveState) {
  const label = state === "saving" ? "Saving…" : state === "saved" && !dirty ? "Saved" : "Save";
  return (
    <div className="flex flex-wrap items-center gap-3 mt-4 pt-4 border-t border-slate-100">
      <Button variant="primary" onClick={onSave} disabled={!dirty || state === "saving"}>{label}</Button>
      {error && <span role="status" className="text-xs text-rose-600">{error}</span>}
    </div>
  );
}

export function Section({ title, hint, save, children }: { title: string; hint?: string; save?: SaveState; children: ReactNode }) {
  const hid = useId();
  return (
    <section aria-labelledby={hid} className="bg-white rounded-2xl border border-slate-200/90 shadow-clay-card">
      <div className="px-5 pt-4 pb-3">
        <div className="min-w-0">
          <h3 id={hid} className="text-sm font-semibold text-ink-primary">{title}</h3>
          {hint && <p className="text-xs text-ink-tertiary">{hint}</p>}
        </div>
      </div>
      <div className="px-5 pb-5">{children}{save && <SectionSave {...save} />}</div>
    </section>
  );
}


/** What every page editing the company record gets from the hub. `saved` is the last saved copy,
 *  kept there so a section still knows what changed after the page is drawn again. */
export type CompanyProps = {
  co: any; setCo: (fn: (s: any) => any) => void; saved: { current: any }; onSave: (patch: Record<string, unknown>) => Promise<unknown>;
};

export function useCompanySections({ co, setCo, saved, onSave }: CompanyProps) {
  if (saved.current == null) saved.current = co;
  const dirtyOf = (sec: SecKey) => snap(co, SECTIONS[sec]) !== snap(saved.current, SECTIONS[sec]);
  const set = (k: string, v: any) => setCo((s: any) => ({ ...s, [k]: v }));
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

  // What starting another job does to the one already running.
  const jobSwitch = () => {
    const v = co?.clock_job_switch || "pause";
    const q = "When someone starts another job";
    return (
      <div className="py-3 border-t border-slate-100">
        <span className="block text-sm text-ink-primary">{q}</span>
        <div role="radiogroup" aria-label={q} className="mt-2 grid grid-cols-1 sm:grid-cols-3 gap-2">
          {JOB_SWITCH.map(([key, label, hint]) => (
            <button key={key} type="button" role="radio" aria-checked={v === key} onClick={() => set("clock_job_switch", key)}
              className={`text-left rounded-xl border p-3 transition-colors ${v === key ? "border-primary bg-primary/5" : "border-slate-200 hover:bg-slate-50"}`}>
              <span className={`block text-sm font-semibold ${v === key ? "text-primary" : "text-ink-primary"}`}>{label}</span>
              <span className="block text-xs text-ink-tertiary mt-0.5">{hint}</span>
            </button>
          ))}
        </div>
        {v !== "pause" && (
          <div className="mt-3 flex items-center gap-3">
            <label htmlFor="clock-max-jobs" className="min-w-0"><span className="block text-sm text-ink-primary">Most jobs at once</span><span className="block text-xs text-ink-tertiary">Starting one more pauses the oldest.</span></label>
            <span className="ml-auto w-20 flex-shrink-0">
              <Select id="clock-max-jobs" value={String(co?.clock_max_jobs || 2)} onChange={(e: any) => set("clock_max_jobs", Number(e.target.value))}>
                {[2, 3, 4, 5].map((n) => <option key={n} value={n}>{n}</option>)}
              </Select>
            </span>
          </div>
        )}
      </div>
    );
  };

  // Private / Shown to customer, for the defaults on new comments and files.
  const visibility = (k: string, label: string) => {
    const v = co?.[k] === "public" ? "public" : "private";
    return (
      <div className="flex flex-wrap items-center gap-3 py-3 border-t border-slate-100 first:border-0">
        <span className="min-w-0 text-sm text-ink-primary">{label}</span>
        <div role="radiogroup" aria-label={label} className="ml-auto inline-flex rounded-lg bg-slate-100 p-0.5 flex-shrink-0">
          {([["private", "Private", "lock"], ["public", "Shown to customer", "visibility"]] as const).map(([val, text, icon]) => (
            <button key={val} type="button" role="radio" aria-checked={v === val} onClick={() => set(k, val)}
              className={`hit44 px-2.5 py-1.5 rounded-md text-xs font-semibold flex items-center gap-1 transition-colors ${v === val ? "bg-white text-ink-primary shadow-sm" : "text-ink-secondary hover:text-ink-primary"}`}>
              <M n={icon} c="text-sm" />{text}
            </button>
          ))}
        </div>
      </div>
    );
  };

  return { set, saveOf, sw, jobSwitch, visibility };
}
