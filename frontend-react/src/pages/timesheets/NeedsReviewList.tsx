import { useState } from "react";
import ControlButton from "../../components/ControlButton";
import { Panel } from "./parts";
import { TAG } from "../orders/jobSheet";
import Drawer from "../../components/Drawer";
import DateField from "../../components/DateField";
import { Field, Input } from "../../components/Field";
import { api, ApiError } from "../../api/client";
import { isoDateTimeLocal } from "../../lib/localDate";

// Decision 6: an approval is refused (409) while time in its period is flagged for review. The
// refusal lists each item (detail.flagged); this shows them with Confirm (accept as it is) and
// Edit (fix the times). Both go through the edit endpoints, which clear the flag and write the
// audit row. A row drops off when it's done; when none are left the manager approves again.
// PR D: time someone logged or changed themself (or the API's) is a "Request"; "Confirm all"
// accepts every row at once (entries in one call, shifts one by one).
export type Flagged = {
  kind: "time_entry" | "shift"; id: string; employee_id: string; employee_name: string;
  date: string; reason: string; started_at?: string | null; ended_at?: string | null;
  request?: boolean; request_reason?: string | null; created_by_name?: string | null;
};

const CONFIRM_REASON = "Confirmed as recorded";

/** The flagged items of a refused approval, or null when the error is something else. */
export function flaggedFrom(err: unknown): Flagged[] | null {
  if (!(err instanceof ApiError) || err.status !== 409) return null;
  try {
    const f = JSON.parse(err.body)?.detail?.flagged;
    return Array.isArray(f) && f.length ? f : null;
  } catch { return null; }
}

const dayText = (iso: string) => new Date(`${iso}T00:00:00`).toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" });
const path = (f: Flagged) => f.kind === "shift" ? `/timeclock/shifts/${f.id}` : `/timeclock/entries/${f.id}`;
const local = (iso?: string | null) => (iso ? isoDateTimeLocal(new Date(iso)) : "");

export default function NeedsReviewList({ items, onDone }: { items: Flagged[]; onDone: () => void }) {
  const [rows, setRows] = useState(items);
  const [busy, setBusy] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [editing, setEditing] = useState<Flagged | null>(null);

  const drop = (...ids: string[]) => setRows((r) => {
    const left = r.filter((x) => !ids.includes(x.id));
    if (!left.length) onDone();
    return left;
  });

  async function confirm(f: Flagged) {
    setBusy(f.id); setErr(null);
    try { await api.patch(path(f), { reason: CONFIRM_REASON }); drop(f.id); }
    catch (e: any) { setErr(e.message || "Could not confirm"); }
    finally { setBusy(null); }
  }

  async function confirmAll() {
    setBusy("all"); setErr(null);
    const done: string[] = [];
    const problems: string[] = [];
    const entries = rows.filter((f) => f.kind === "time_entry");
    if (entries.length) {
      try {
        const r = await api.post<{ skipped?: { id: string; why: string }[] }>("/timeclock/entries/confirm", { ids: entries.map((f) => f.id), reason: CONFIRM_REASON });
        const skipped = new Map((r?.skipped || []).map((x) => [x.id, x.why]));
        entries.forEach((f) => { if (skipped.has(f.id)) problems.push(`${f.employee_name}: ${skipped.get(f.id)}`); else done.push(f.id); });
      } catch (e: any) { problems.push(e.message || "Could not confirm the time entries"); }
    }
    for (const f of rows.filter((x) => x.kind === "shift")) {
      try { await api.patch(path(f), { reason: CONFIRM_REASON }); done.push(f.id); }
      catch (e: any) { problems.push(`${f.employee_name}: ${e.message || "could not confirm the shift"}`); }
    }
    if (problems.length) setErr(`Not confirmed. ${problems.join(". ")}.`);
    setBusy(null);
    if (done.length) drop(...done);
  }

  if (!rows.length) return null;
  return (
    <>
      <Panel title="Needs review" note={`${rows.length} to go. Confirm or edit each one, then approve again.`}
        action={rows.length > 1 && <ControlButton variant="main" busy={busy === "all"} disabled={!!busy && busy !== "all"} onClick={confirmAll} className="max-sm:h-11">Confirm all</ControlButton>}>
        {err && <p role="alert" className="px-4 pt-3 text-label font-medium text-rose-700">{err}</p>}
        <ul className="divide-y divide-hairline">
          {rows.map((f) => (
            <li key={`${f.kind}:${f.id}`} className="px-4 py-3 flex flex-wrap items-center gap-x-4 gap-y-2 text-sm">
              <div className="flex items-center gap-2">
                <ControlButton className="max-sm:h-11" busy={busy === f.id} disabled={busy === "all"} onClick={() => confirm(f)}>Confirm</ControlButton>
                <ControlButton className="max-sm:h-11" disabled={busy === f.id || busy === "all"} onClick={() => setEditing(f)}>Edit</ControlButton>
              </div>
              <div className="min-w-0 flex-1">
                <div className="flex items-center gap-2">
                  <span className="font-medium text-ink-primary">{f.employee_name}</span>
                  <span className="text-ink-secondary tabular-nums">{dayText(f.date)}</span>
                  {f.kind === "shift" && <span className={`${TAG} bg-slate-100 text-ink-secondary`}>Shift</span>}
                  {f.request && <span className={`${TAG} bg-amber-100 text-amber-900`}>Request</span>}
                </div>
                <div className="mt-0.5 text-label text-ink-tertiary">{f.reason}</div>
              </div>
            </li>
          ))}
        </ul>
      </Panel>
      {editing && <EditFlagged item={editing} onClose={() => setEditing(null)} onSaved={() => { const id = editing.id; setEditing(null); drop(id); }} />}
    </>
  );
}

/** Fix the times of one entry or shift. `reason` is why it needs a look, when there is one. */
export function EditFlagged({ item, onClose, onSaved }: { item: Flagged; onClose: () => void; onSaved: () => void }) {
  const shift = item.kind === "shift";
  const was = { start: local(item.started_at), end: local(item.ended_at) };
  const [start, setStart] = useState(was.start);
  const [end, setEnd] = useState(was.end);
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  async function save() {
    if (shift && !reason.trim()) { setErr("Say why the shift is being corrected"); return; }
    if (!start || (was.end && !end)) { setErr(`Enter when it ${start ? "ended" : "started"}`); return; }
    setBusy(true); setErr(null);
    // Only a time that was changed is sent: the boxes hold whole minutes, so sending an untouched
    // one would move the clock's own punch by its seconds.
    const body: Record<string, string> = {};
    if (start !== was.start) body.started_at = new Date(start).toISOString();
    if (end !== was.end) body.ended_at = new Date(end).toISOString();
    if (reason.trim()) body.reason = reason.trim();
    try { await api.patch(path(item), body); onSaved(); }
    catch (e: any) { setErr(e.message || "Could not save"); setBusy(false); }
  }

  const title = shift ? "Edit shift" : "Edit time entry";
  return (
    <Drawer title={title} label={title} size="sm" sub={`${item.employee_name}, ${dayText(item.date)}`} onClose={onClose}
      footer={<><ControlButton variant="main" busy={busy} onClick={save} className="max-sm:h-11">Save</ControlButton><ControlButton onClick={onClose} className="max-sm:h-11">Cancel</ControlButton></>}>
      <div className="form-sheet space-y-4">
      {err && <p role="alert" className="text-label font-medium text-rose-700">{err}</p>}
      {item.reason && <p className="text-label font-medium text-amber-800">{item.reason}</p>}
      <Field label="Started at"><DateField mode="datetime" value={start} onChange={setStart} label="Started at" /></Field>
      <Field label="Ended at"><DateField mode="datetime" value={end} onChange={setEnd} label="Ended at" /></Field>
      <Field label="Reason" htmlFor="nr-reason"><Input id="nr-reason" value={reason} onChange={(e) => setReason(e.target.value)} maxLength={500} placeholder={shift ? "e.g. forgot to clock out at 5 pm" : "e.g. checked with the technician"} /></Field>
      </div>
    </Drawer>
  );
}
