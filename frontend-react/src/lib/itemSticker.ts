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
