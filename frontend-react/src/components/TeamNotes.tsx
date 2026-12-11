import { useEffect, useState } from "react";
import { api } from "../api/client";
import { fmtServerTime } from "../lib/serverTime";
import { buttonClass } from "./Button";
import { M } from "./Shell";

// P2-12 (owner decision D12): the job / customer note box. A team note is internal: it is saved on
// the job or the customer and shows in their chats as a yellow "Team note" entry. The server never
// sends it anywhere; it can only leave the shop in the customer's own data export, which the hint says.
export type TeamNote = { id: string; body: string; author?: string | null; created_at?: string | null };

export const TEAM_NOTE_HINT = "Team notes can be shown to the customer if they ask for their data.";

export function TeamNoteEntry({ note }: { note: TeamNote }) {
  return (
    <div data-testid="team-note" className="rounded-xl border border-amber-200 bg-amber-50 px-3 py-2">
      <div className="flex items-center gap-1.5 text-[11px] font-semibold text-amber-800">
        <M n="lock" c="text-xs" />
        <span>Team note{note.author ? ` · ${note.author}` : ""}</span>
        {note.created_at && <span className="ml-auto font-normal text-amber-700/80 tabular-nums">{fmtServerTime(note.created_at)}</span>}
      </div>
      <p className="mt-0.5 text-[13px] leading-relaxed text-ink-primary whitespace-pre-wrap break-words">{note.body}</p>
    </div>
  );
}

export default function TeamNotes({ orderId, clientId, readOnly = false }: { orderId?: string; clientId?: string; readOnly?: boolean }) {
  const [notes, setNotes] = useState<TeamNote[] | null>(null);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const q = orderId ? `order_id=${encodeURIComponent(orderId)}` : `client_id=${encodeURIComponent(clientId || "")}`;

  useEffect(() => {
    let live = true;
    setNotes(null);
    api.get<{ items: TeamNote[] }>(`/chats/notes?${q}`)
      .then((r) => { if (live) setNotes(r.items || []); })
      .catch(() => { if (live) setNotes([]); });
    return () => { live = false; };
  }, [q]);

  async function add() {
    const body = text.trim();
    if (!body || busy) return;
    setBusy(true); setErr(null);
    try {
      const n = await api.post<TeamNote>("/chats/notes", orderId ? { order_id: orderId, body } : { client_id: clientId, body });
      setNotes((cur) => [n, ...(cur || [])]);
      setText("");
    } catch (e) {
      setErr((e as Error)?.message || "Couldn't save the note. Try again.");
    } finally { setBusy(false); }
  }

  return (
    <div className="space-y-2" data-testid="team-notes">
      <div className="text-xs font-medium text-ink-secondary">Team notes <span className="font-normal text-ink-tertiary">(only your team sees these)</span></div>
      {!readOnly && (
        <div className="flex items-start gap-2">
          <textarea value={text} onChange={(e) => setText(e.target.value)} rows={2} maxLength={4000}
            aria-label="Team note" placeholder="Add a note for your team…"
            onKeyDown={(e) => { if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) { e.preventDefault(); void add(); } }}
            className="glass-input rounded-xl px-3 py-2 text-sm w-full resize-none" />
          <button type="button" onClick={add} disabled={busy || !text.trim()} className={buttonClass("secondary", "md")}>Add note</button>
        </div>
      )}
      <p className="text-[11px] text-ink-tertiary">{TEAM_NOTE_HINT}</p>
      {err && <p role="alert" className="text-xs text-rose-700">{err}</p>}
      {notes && notes.length > 0 && (
        <div className="space-y-1.5 max-h-64 overflow-y-auto">
          {notes.map((n) => <TeamNoteEntry key={n.id} note={n} />)}
        </div>
      )}
    </div>
  );
}
