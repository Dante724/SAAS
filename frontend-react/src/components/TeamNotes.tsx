import { useEffect, useState } from "react";
import { api } from "../api/client";
import { confirmDialog } from "../lib/dialog";
import { newDraft, useDraft, type Draft } from "../lib/draft";
import { fmtServerTime } from "../lib/serverTime";
import { fmtAt, useShopTz } from "../lib/shopTime";
import { buttonClass } from "./Button";
import { controlClass } from "./ControlButton";
import { M } from "./Shell";

// P2-12 (owner decision D12): the job / customer note box. A team note is internal: it is saved on
// the job or the customer and shows in their chats as a yellow "Team note" entry. The server never
// sends it anywhere; it can only leave the shop in the customer's own data export, which the hint says.
export type TeamNote = { id: string; body: string; author?: string | null; created_at?: string | null; can_delete?: boolean };

export const TEAM_NOTE_HINT = "Team notes can be shown to the customer if they ask for their data.";

// onDelete is passed by the note box only; the chat timeline shows notes without a delete control.
export function TeamNoteEntry({ note, when, onDelete }: { note: TeamNote; /** The time as the screen around it writes it. */ when?: string; onDelete?: () => void }) {
  return (
    <div data-testid="team-note" className="rounded-xl border border-slate-200 bg-white px-3 py-2">
      <div className="flex items-center gap-1.5 text-xs font-semibold text-amber-700">
        <M n="lock" c="text-xs shrink-0" />
        <span className="min-w-0 truncate" title={note.author ? `Team note · ${note.author}` : undefined}>Team note{note.author ? ` · ${note.author}` : ""}</span>
        {note.created_at && <span className="ml-auto shrink-0 whitespace-nowrap font-normal text-ink-tertiary tabular-nums">{when || fmtServerTime(note.created_at)}</span>}
        {onDelete && (
          <button type="button" onClick={onDelete} aria-label="Delete note" title="Delete note"
            className={`${note.created_at ? "" : "ml-auto "}-mr-1 grid shrink-0 h-6 w-6 place-items-center rounded-md text-ink-tertiary hover:bg-slate-100 hover:text-rose-700`}>
            <M n="delete" c="text-xs" />
          </button>
        )}
      </div>
      <p className="mt-0.5 text-sm leading-relaxed text-ink-primary whitespace-pre-wrap break-words">{note.body}</p>
    </div>
  );
}

export default function TeamNotes({ orderId, clientId, readOnly = false, sheet = false, draft, onChanged }: { orderId?: string; clientId?: string; readOnly?: boolean;
  /** On an open job: the box, the hint, then the button under them. */ sheet?: boolean;
  /** Kept by the job, so half a note survives a tab change. */ draft?: Draft<{ text: string }>; onChanged?: () => void }) {
  const tz = useShopTz();
  const [notes, setNotes] = useState<TeamNote[] | null>(null);
  const [own] = useState(() => newDraft({ text: "" }));
  const box = draft ?? own;
  const { text } = useDraft(box);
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
      box.set({ text: "" }); onChanged?.();
    } catch (e) {
      setErr((e as Error)?.message || "Couldn't save the note. Try again.");
    } finally { setBusy(false); }
  }

  async function remove(n: TeamNote) {
    if (!(await confirmDialog("Delete this team note? This can't be undone.", { title: "Delete note", confirmLabel: "Delete", danger: true }))) return;
    setErr(null);
    try {
      await api.del(`/chats/notes/${encodeURIComponent(n.id)}`);
      setNotes((cur) => (cur || []).filter((x) => x.id !== n.id)); onChanged?.();
    } catch (e) {
      setErr((e as Error)?.message || "Couldn't delete the note. Try again.");
    }
  }

  return (
    <div className="space-y-2" data-testid="team-notes">
      <div className={sheet ? "text-label font-medium text-ink-secondary" : "text-xs font-medium text-ink-secondary"}>Team notes <span className="font-normal text-ink-tertiary">(only your team sees these)</span></div>
      {!readOnly && (
        <div className={sheet ? "" : "flex items-start gap-2"}>
          <textarea value={text} onChange={(e) => box.set({ text: e.target.value })} rows={sheet ? 3 : 2} maxLength={4000}
            aria-label="Team note" placeholder="Add a note for your team…"
            onKeyDown={(e) => { if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) { e.preventDefault(); void add(); } }}
            className={sheet ? "glass-input block w-full" : "glass-input rounded-xl px-3 py-2 text-sm w-full resize-none"} />
          {sheet && <p className="mt-2 text-xs text-ink-tertiary">{TEAM_NOTE_HINT}</p>}
          <button type="button" onClick={add} disabled={busy || !text.trim()} aria-label="Add note for your team" className={sheet ? controlClass("plain", false, "mt-3 max-sm:h-11") : buttonClass("secondary", "md")}>Add note</button>
        </div>
      )}
      {!(sheet && !readOnly) && <p className="text-xs text-ink-tertiary">{TEAM_NOTE_HINT}</p>}
      {err && <p role="alert" className="text-xs text-rose-700">{err}</p>}
      {notes && notes.length > 0 && (
        <div className="space-y-1.5 max-h-64 overflow-y-auto">
          {notes.map((n) => <TeamNoteEntry key={n.id} note={n} when={sheet ? fmtAt(n.created_at, tz) : undefined} onDelete={n.can_delete && !readOnly ? () => void remove(n) : undefined} />)}
        </div>
      )}
    </div>
  );
}
