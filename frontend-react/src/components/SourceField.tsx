// P3-09 — where the customer came from, as one compact field on the job, client and inquiry
// screens: "Google Maps · Spring promo" with an Edit button. The value is recorded by itself (P3-06,
// P3-07); a change here is a correction: it needs the "Create tickets" right and goes to the
// activity log. A client's FIRST source is simply recorded with the client-edit right (firstRight),
// as on the client form. Without the right the field is greyed with the reason, never hidden.
import { useEffect, useState } from "react";
import { api } from "../api/client";
import { useMe } from "../context/Me";
import DirectorySelect from "./DirectorySelect";
import { buttonClass } from "./Button";
import { M } from "./Shell";

export type Marketing = { source: string | null; campaign: string | null; medium: string | null };
export type SourceEntity = "order" | "client" | "lead" | "sale";

const EMPTY: Marketing = { source: null, campaign: null, medium: null };
const field = "glass-input h-9 rounded-xl px-2.5 text-xs w-full";
export const NO_RIGHT = "Needs the Create work orders right";

// "Show medium" is a shop setting: read once per page load.
let mediumSetting: Promise<boolean> | null = null;
export function showMedium(): Promise<boolean> {
  mediumSetting ||= api.get<{ show_medium: boolean }>("/marketing/settings").then((r) => !!r.show_medium).catch(() => false);
  return mediumSetting;
}
export function resetMediumSetting() { mediumSetting = null; }

export function describeSource(m: Marketing | null | undefined, withMedium = false): string {
  if (!m?.source) return "Not recorded";
  return [m.source, m.campaign, withMedium ? m.medium : null].filter(Boolean).join(" · ");
}

export default function SourceField({ entity, id, value, onSaved, label = "Source", firstRight, plain = false }: {
  entity: SourceEntity; id: string; value?: Marketing | null; onSaved?: (m: Marketing) => void; label?: React.ReactNode;
  /** the right that may record a FIRST source (clients: "can_create_clients"); a change always needs Create tickets */
  firstRight?: string;
  /** On an open job: the value as text with Edit beside it. Without the right there is no Edit. */
  plain?: boolean;
}) {
  const { can } = useMe();
  const [cur, setCur] = useState<Marketing>(value || EMPTY);
  const allowed = can("can_create_tickets") || (!!firstRight && !cur.source && can(firstRight));
  const [draft, setDraft] = useState<Marketing | null>(null);
  const [medium, setMedium] = useState(false);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => { setCur(value || EMPTY); }, [value?.source, value?.campaign, value?.medium]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { let on = true; showMedium().then((v) => on && setMedium(v)); return () => { on = false; }; }, []);

  async function save() {
    if (!draft) return;
    setBusy(true); setErr("");
    try {
      const r = await api.put<Marketing>(`/marketing/source/${entity}/${id}`, {
        source: draft.source || null, campaign: draft.source ? draft.campaign || null : null,
        // hidden medium is kept for the same source (it came from a tracked link), dropped for a new one
        medium: !draft.source ? null : medium ? draft.medium || null : draft.source === cur.source ? cur.medium : null,
      });
      setCur(r); setDraft(null); onSaved?.(r);
    } catch (e: any) { setErr(e.message || "Couldn't save the source"); }
    finally { setBusy(false); }
  }

  if (draft) {
    return (
      <div className={plain ? "col-span-full space-y-2" : "rounded-xl border border-slate-200 bg-white p-3 space-y-2"} role="group" aria-label="Edit source">
        <div className="grid grid-cols-2 gap-2">
          <label className="space-y-1 text-xs font-medium text-ink-tertiary">Source
            <DirectorySelect dirKey="lead_source" value={draft.source || ""} onChange={(v) => setDraft({ ...draft, source: v || null })} className={field} placeholder="Not recorded" /></label>
          <label className="space-y-1 text-xs font-medium text-ink-tertiary">Campaign
            <DirectorySelect dirKey="campaign" value={draft.campaign || ""} onChange={(v) => setDraft({ ...draft, campaign: v || null })} className={field} placeholder="None" /></label>
          {medium && <label className="space-y-1 text-xs font-medium text-ink-tertiary col-span-2">Medium
            <input aria-label="Medium" value={draft.medium || ""} onChange={(e) => setDraft({ ...draft, medium: e.target.value || null })} placeholder="cpc, email…" className={field} /></label>}
        </div>
        <p className="text-xs text-ink-tertiary">The change is saved in the activity log.</p>
        {err && <p role="alert" className="text-xs text-rose-600">{err}</p>}
        <div className="flex justify-start gap-2">
          <button type="button" onClick={save} disabled={busy} className={buttonClass("primary", "sm")}>Save</button>
          <button type="button" onClick={() => { setDraft(null); setErr(""); }} className={buttonClass("secondary", "sm")}>Cancel</button>
        </div>
      </div>
    );
  }

  if (plain) return (
    <div className="min-w-0">
      <div className="text-label text-ink-tertiary">{label}</div>
      <div className="mt-1 flex min-h-[20px] items-center gap-3 text-sm">
        <span className={`min-w-0 truncate ${cur.source ? "text-ink-primary" : "text-ink-tertiary"}`}>{describeSource(cur, medium)}</span>
        {allowed && <button type="button" onClick={() => setDraft({ ...cur })} aria-label="Edit source" className="hit44 rounded text-label font-medium text-primary hover:underline">Edit</button>}
      </div>
    </div>
  );

  return (
    <div title={allowed ? undefined : NO_RIGHT}>
      <span className="block text-xs font-semibold text-ink-tertiary mb-1">{label}</span>
      <div className={`flex items-center gap-2 rounded-xl border border-slate-200 px-3 py-2 ${allowed ? "bg-white" : "bg-slate-50 opacity-70"}`}>
        <M n="campaign" c="text-sm text-ink-tertiary" />
        <span className={`flex-1 min-w-0 truncate text-sm ${cur.source ? "font-semibold text-ink-primary" : "text-ink-tertiary"}`}>{describeSource(cur, medium)}</span>
        <button type="button" disabled={!allowed} onClick={() => setDraft({ ...cur })} aria-label="Edit source"
          className="text-xs font-semibold text-primary disabled:text-ink-tertiary disabled:cursor-not-allowed">Edit</button>
      </div>
      {!allowed && <p className="mt-1 text-xs text-ink-tertiary">{NO_RIGHT}</p>}
    </div>
  );
}
