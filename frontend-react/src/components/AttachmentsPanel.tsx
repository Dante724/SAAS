import { useEffect, useRef, useState } from "react";
import { FileText, Paperclip, Trash2 } from "lucide-react";
import Button from "./Button";
import LockNote from "./LockNote";
import AuthedImage from "./AuthedImage";
import { openAuthedDoc } from "../api/client";
import { confirmDialog } from "../lib/dialog";
import { ACCEPT, MAX_FILES, addAttachment, countText, isImage, listAttachments, removeAttachment, type Attachment, type RecordType } from "../lib/attachments";

const size = (n?: number) => (!n ? "" : n >= 1024 * 1024 ? `${(n / 1024 / 1024).toFixed(1)} MB` : `${Math.max(1, Math.round(n / 1024))} KB`);
const open = (a: Attachment) => openAuthedDoc(a.url.replace(/^\/api/, "")).catch(() => undefined);

/** P2-10: receipts and bills on a transaction or an expense. Add is the main action, on the left.
 *  A role that may not add files doesn't see Add at all (`canAdd={false}`, owner rule 22 Dec 2026,
 *  like Orderry); any other block (the record is full, or a caller's `addBlockedReason`) keeps it
 *  visible, greyed, with the reason underneath. */
export default function AttachmentsPanel({ recordType, recordId, initial, canAdd = true, addBlockedReason, removeBlockedReason, onChange }: {
  recordType: RecordType;
  recordId: string;
  initial?: Attachment[];
  canAdd?: boolean;                     // false = the role may not add files: Add is left out, no note
  addBlockedReason?: string | null;     // a non-permission reason Add is off; null = may add
  removeBlockedReason?: string | null;  // from the server: no "Correct account transactions", or already sent to QuickBooks
  onChange?: (count: number) => void;
}) {
  // A role without "Correct account transactions" sees no Remove at all (like Orderry); a QuickBooks
  // lock is not about the role, so that one keeps the greyed button and its reason.
  const noRemoveRight = !!removeBlockedReason && /Correct account transactions/.test(removeBlockedReason);
  const [items, setItems] = useState<Attachment[] | null>(initial ?? null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const input = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (initial) { setItems(initial); return; }
    listAttachments(recordType, recordId).then(setItems).catch(() => setItems([]));
  }, [recordType, recordId, initial]);

  const count = items?.length ?? 0;
  const full = count >= MAX_FILES;
  const blocked = !canAdd ? null : addBlockedReason || (full ? `This record already has ${MAX_FILES} files. Remove one to add another.` : null);

  async function pick(files: FileList | null) {
    if (!files?.length) return;
    setBusy(true); setErr(null);
    try {
      let next = items || [];
      for (const f of Array.from(files).slice(0, MAX_FILES - count)) next = await addAttachment(recordType, recordId, f);
      setItems(next); onChange?.(next.length);
    } catch (e: any) { setErr(e?.message || "The file wasn't added. Try again."); }
    finally { setBusy(false); if (input.current) input.current.value = ""; }
  }
  async function remove(a: Attachment) {
    if (!(await confirmDialog(`Remove ${a.name || "this file"}? It is deleted for good.`, { title: "Remove file", confirmLabel: "Remove" }))) return;
    try { await removeAttachment(a.id); const next = (items || []).filter((x) => x.id !== a.id); setItems(next); onChange?.(next.length); }
    catch (e: any) { setErr(e?.message || "The file wasn't removed. Try again."); }
  }

  return (
    <section aria-label="Receipts and files" className="space-y-2.5">
      <div className="flex items-baseline justify-between gap-2">
        <h3 className="text-sm font-semibold text-ink-primary">Receipts and files</h3>
        <span className="text-xs text-ink-tertiary tabular-nums" data-testid="attachment-count">{countText(count)}</span>
      </div>
      {canAdd && <div className="flex items-center gap-2">
        <Button variant="secondary" icon={<Paperclip size={14} aria-hidden />} busy={busy} disabled={!!blocked}
          onClick={() => input.current?.click()}>{busy ? "Adding…" : "Add receipt"}</Button>
        <span className="text-xs text-ink-tertiary">Photo or PDF, up to 10 MB</span>
        <input ref={input} type="file" accept={ACCEPT} multiple className="hidden" aria-label="Choose receipt files"
          onChange={(e) => pick(e.target.files)} />
      </div>}
      {blocked && <LockNote testId="attachments-lock">{blocked}</LockNote>}
      {err && <p role="alert" className="text-xs text-rose-700">{err}</p>}
      {items === null && <div className="h-16 rounded-xl bg-slate-50 animate-pulse" />}
      {items?.length === 0 && <p className="text-xs text-ink-tertiary rounded-xl border border-dashed border-slate-200 px-3 py-4 text-center">No receipt yet.</p>}
      {!!items?.length && (
        <ul className="grid grid-cols-2 sm:grid-cols-3 gap-2">
          {items.map((a) => (
            <li key={a.id} className="group relative rounded-xl border border-slate-200 bg-white overflow-hidden">
              <button type="button" onClick={() => open(a)} className="block w-full text-left" aria-label={`Open ${a.name || "file"}`}>
                {isImage(a)
                  ? <AuthedImage src={a.url} alt={a.name || "Receipt"} className="h-24 w-full object-cover bg-slate-50" />
                  : <span className="h-24 w-full flex items-center justify-center bg-slate-50 text-ink-tertiary"><FileText size={28} aria-hidden /></span>}
                <span className="block px-2 py-1.5">
                  <span className="block text-xs font-medium text-ink-primary truncate">{a.name || "File"}</span>
                  <span className="block text-xs text-ink-tertiary">{size(a.size_bytes)}</span>
                </span>
              </button>
              {!noRemoveRight && <button type="button" onClick={() => remove(a)} disabled={!!removeBlockedReason}
                aria-label={`Remove ${a.name || "file"}`} title={removeBlockedReason || undefined}
                className="absolute top-1.5 right-1.5 rounded-lg bg-white/90 border border-slate-200 p-1 text-ink-tertiary hover:text-rose-700 disabled:opacity-50 disabled:cursor-not-allowed disabled:hover:text-ink-tertiary">
                <Trash2 size={14} aria-hidden />
              </button>}
            </li>
          ))}
        </ul>
      )}
      {!!items?.length && removeBlockedReason && !noRemoveRight && removeBlockedReason !== blocked && (
        <LockNote testId="attachments-remove-lock">{`Remove is off. ${removeBlockedReason}.`}</LockNote>
      )}
    </section>
  );
}
