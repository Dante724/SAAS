// A small QR sticker for one of an item's numbers. Scanning it opens the item.
import { api } from "../api/client";
import { printHtmlInFrame } from "./safeHtml";

export type StickerNumber = "serial" | "vin" | "hin" | "imei";

export async function printItemSticker(assetId: string, number?: StickerNumber, print: (html: string) => void = printHtmlInFrame): Promise<void> {
  const r = await api.get<{ html: string }>(`/assets/${assetId}/sticker${number ? `?number=${number}` : ""}`);
  print(r.html);
}

/** At intake: only for an item Tekly just numbered, and only while the shop keeps this switched on.
 *  Never fails the job; a print problem only shows up as a missing print. */
export async function autoPrintSticker(assetId: string | undefined, print: (html: string) => void = printHtmlInFrame): Promise<boolean> {
  if (!assetId) return false;
  try {
    const s = await api.get<{ asset_sticker_auto?: boolean }>("/staff/inventory-settings");
    if (s?.asset_sticker_auto === false) return false;
    await printItemSticker(assetId, undefined, print);
    return true;
  } catch { return false; }
}

export type ItemLabel = { id: string; asset_id: string | null; name: string; number: string | null; qr: string | null; bar: string | null; code: string | null };
export type JobLabels = { items: ItemLabel[]; css: string };

/** The labels of a job's items, drawn by the server: what the screen shows is what prints. */
export const jobLabels = (orderId: string) => api.post<JobLabels>(`/orders/${orderId}/items/labels`, {});

/** One label per page. */
export const labelsPage = (css: string, labels: string[]) =>
  `<!doctype html><html><head><meta charset="utf-8"><style>${css}</style></head><body>${labels.join("")}</body></html>`;

/** At intake, for a job with several items: the ones Tekly just numbered (`which`, by place) in one print. */
export async function autoPrintLabels(orderId: string, which: number[], print: (html: string) => void = printHtmlInFrame): Promise<number> {
  try {
    const s = await api.get<{ asset_sticker_auto?: boolean }>("/staff/inventory-settings");
    if (s?.asset_sticker_auto === false) return 0;
    const r = await jobLabels(orderId), labels = which.flatMap((i) => r.items[i]?.qr || []);
    if (labels.length) print(labelsPage(r.css, labels));
    return labels.length;
  } catch { return 0; }
}
