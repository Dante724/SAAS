// Two windows opened from an open job's ⋯ menu: a short AI summary of the job, and a note or files
// the customer sees on their tracking page. The Activity panel's own notes are for the team only.
import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { api } from "../../api/client";
import ControlButton from "../../components/ControlButton";
import Dialog from "../../components/Dialog";
import { M } from "../../components/Shell";
import type { Flash } from "../../lib/delivery";
import { dataUrlMime, fileForUpload } from "../../lib/media";
import { LABEL } from "./jobSheet";

const TOUCH = "max-sm:h-11";

export function JobSummary({ orderId, onClose }: { orderId: string; onClose: () => void }) {
  const [text, setText] = useState("");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(true);
  const asked = useRef(false);
  async function ask() {
    setBusy(true); setErr("");
    try { const r = await api.post<{ summary?: string; text?: string }>(`/ai/orders/${orderId}/summary`, {}); setText(r.summary || r.text || "No summary."); }
    catch (e: any) { setErr(e.message || "Couldn't summarize this job"); }
    finally { setBusy(false); }
  }
  useEffect(() => { if (!asked.current) { asked.current = true; void ask(); } /* eslint-disable-next-line react-hooks/exhaustive-deps */ }, []);
  return createPortal(
    <Dialog size="form" title="Job summary" sub="What has happened on this job so far, in a few lines." onClose={onClose}
      footer={<>
        <ControlButton variant="main" className={TOUCH} onClick={onClose}>Close</ControlButton>
        <ControlButton className={TOUCH} busy={busy} onClick={ask}>{busy ? "Summarizing…" : "Regenerate"}</ControlButton>
      </>}>
      {err ? <p role="alert" className="text-label text-rose-700">{err}</p>
        : text ? <p className="whitespace-pre-line text-sm leading-[22px] text-ink-primary">{text}</p>
        : <p role="status" className="text-sm text-ink-tertiary">Summarizing…</p>}
    </Dialog>, document.body);
}

export function ShareWithCustomer({ orderId, onClose, onFlash, onShared }: { orderId: string; onClose: () => void; onFlash: Flash; onShared: () => void }) {
  const [text, setText] = useState("");
  const [files, setFiles] = useState<File[]>([]);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  async function share() {
    const body = text.trim();
    if (busy || (!body && !files.length)) return;
    setBusy(true); setErr("");
    let sent = 0;
    try {
      if (!files.length) await api.post(`/feed/order/${orderId}`, { item_type: "comment", body, visibility: "client" });
      for (const f of files) {
        const data = await fileForUpload(f);
        await api.post(`/feed/order/${orderId}`, { item_type: f.type.startsWith("image/") ? "photo" : "file", media_data: data, media_name: f.name,
          media_mime: dataUrlMime(data, f.type) || undefined, body: sent ? undefined : body || undefined, visibility: "client" });
        sent += 1;
      }
      onShared(); onFlash("Shared. The customer can see it on their tracking page."); onClose();
    } catch (e: any) {
      // What went up stays; only the rest is tried again.
      if (sent) { setFiles((cur) => cur.slice(sent)); setText(""); onShared(); }
      setErr(e.message || "That wasn't shared. Try again.");
    } finally { setBusy(false); }
  }
  return createPortal(
    <Dialog size="form" title="Share with the customer" sub="They see it on their tracking page. Nothing is sent to them." onClose={onClose}
      footer={<>
        <ControlButton variant="main" className={TOUCH} busy={busy} disabled={!text.trim() && !files.length} onClick={share}>{busy ? "Sharing…" : "Share"}</ControlButton>
        <ControlButton className={TOUCH} onClick={onClose} disabled={busy}>Cancel</ControlButton>
      </>}>
      <div>
        <label htmlFor="wo-share-text" className={LABEL}>Note</label>
        <textarea id="wo-share-text" value={text} onChange={(e) => setText(e.target.value)} rows={4} maxLength={4000} className="glass-input block w-full text-ink-primary" />
      </div>
      {files.length > 0 && (
        <ul className="flex flex-col gap-1">
          {files.map((f, i) => (
            <li key={`${f.name}-${i}`} className="flex items-center justify-between gap-2 text-label text-ink-secondary">
              <span className="truncate">{f.name}</span>
              <button type="button" onClick={() => setFiles(files.filter((_, j) => j !== i))} aria-label={`Remove ${f.name}`} className="hit44 shrink-0 rounded text-label font-medium hover:text-ink-primary">Remove</button>
            </li>
          ))}
        </ul>
      )}
      <label className="hit44 inline-flex cursor-pointer items-center gap-1.5 rounded text-label font-medium text-ink-secondary focus-within:ring-2 focus-within:ring-primary hover:text-ink-primary">
        <input type="file" multiple className="sr-only" aria-label="Attach photo or file" onChange={(e) => { setFiles([...files, ...Array.from(e.target.files || [])]); e.currentTarget.value = ""; }} />
        <M n="attach_file" c="text-base text-ink-tertiary" />Photo or file
      </label>
      {err && <p role="alert" className="text-label text-rose-700">{err}</p>}
    </Dialog>, document.body);
}
