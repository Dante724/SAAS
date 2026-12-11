// P2-09/P2-10: files on money records (a receipt on an expense or a transaction).
// The file goes up inline with the attach request (never a blob id), photos shrunk on the device
// first with the shared settings (lib/media.ts); the server checks again and shrinks again.
import { api } from "../api/client";
import { readAsDataUrl } from "./files";
import { FileTooLargeError, MEDIA_MAX_BYTES, dataUrlBytes, shrinkPhotoFile } from "./media";

export type RecordType = "transaction" | "expense";
export type Attachment = { id: string; url: string; name?: string | null; mime?: string | null; size_bytes?: number; created_at?: string | null; by?: string | null };

/** Same number as the server (services/record_attachments.MAX_FILES). */
export const MAX_FILES = 10;
export const ACCEPT = "image/*,application/pdf";
export const FULL_MESSAGE = `This record already has ${MAX_FILES} files. Remove one to add another.`;

export const isImage = (a: Pick<Attachment, "mime">) => (a.mime || "").startsWith("image/");

/** What a file adds: a photo redrawn small, anything else as it is. Throws when over the limit. */
export async function filePayload(f: File): Promise<{ data: string; name: string; mime?: string }> {
  const shrunk = await shrinkPhotoFile(f);
  const data = shrunk ?? (await readAsDataUrl(f));
  if (dataUrlBytes(data) > MEDIA_MAX_BYTES) throw new FileTooLargeError();
  const mime = shrunk ? data.slice(5, data.indexOf(";")) : f.type || undefined;
  const name = shrunk && mime === "image/jpeg" ? f.name.replace(/\.[^.]+$/, "") + ".jpg" : f.name;
  return { data, name, mime };
}

/** Counter text under the panel's title: "3 of 10 files". */
export const countText = (n: number) => `${n} of ${MAX_FILES} files`;

export async function listAttachments(type: RecordType, id: string): Promise<Attachment[]> {
  return (await api.get<{ items: Attachment[] }>(`/finance/attachments/${type}/${encodeURIComponent(id)}`)).items || [];
}

export async function addAttachment(type: RecordType, id: string, f: File): Promise<Attachment[]> {
  const body = await filePayload(f);
  return (await api.post<{ items: Attachment[] }>(`/finance/attachments/${type}/${encodeURIComponent(id)}`, body)).items || [];
}

export async function removeAttachment(attachmentId: string): Promise<void> {
  await api.del(`/finance/attachments/${encodeURIComponent(attachmentId)}`);
}
