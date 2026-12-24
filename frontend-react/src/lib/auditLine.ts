/** One time-entry history row as plain words. The server sends `text` ("Confirmed",
    "Changed start from 09:00 to 09:30"); older rows fall back to humanized keys, never raw
    `needs_review: True → False`. */
export type AuditRow = { action?: string; field?: string | null; old?: unknown; new?: unknown; text?: string | null };

const words = (k: string) => { const s = k.replace(/_/g, " ").trim(); return s ? s[0].toUpperCase() + s.slice(1) : ""; };
const val = (v: unknown) => (v == null || v === "" ? "—" : v === true || v === "True" ? "yes" : v === false || v === "False" ? "no" : String(v));

export function auditLine(a: AuditRow): string {
  if (a.text) return a.text;
  let s = words(a.action || "");
  if (a.field) s += ` ${a.field.replace(/_/g, " ")}`;
  if (a.old != null || a.new != null) s += `: ${val(a.old)} → ${val(a.new)}`;
  return s;
}
