// The items typed in on a new job. One is open in the form at a time, the others are rows.
import { itemNumber, type ItemMatch } from "../../../components/ItemNumberBox";

export type ItemDraft = {
  id: string; group: string; brand: string; model: string; serial: string; imei: string; vin: string; hin: string;
  color: string; condition: string; moreOpen: boolean;
  passcode: string;                 // its unlock code, so the bench can test it. Stored locked on the item.
  item: ItemMatch | null;           // one the shop already has, picked in the number box
  taken: string;                    // the number Tekly gave an item without one (Generate)
  newOwner: boolean;
  custom: Record<string, any>;      // the shop's own item fields
  filled: string;                   // what the shop's rules filled in there, so it isn't taken for typing
  wrong: string;
  waiting: boolean;                 // Generate was tapped and its number is on the way
};

let made = 0;
export const blankItem = (): ItemDraft => ({ id: `item-${++made}`, group: "", brand: "", model: "", serial: "", imei: "", vin: "", hin: "", color: "",
  condition: "", moreOpen: false, passcode: "", item: null, taken: "", newOwner: false, custom: {}, filled: "{}", wrong: "", waiting: false });

/** Nothing typed, picked or generated for it yet. */
export const isBlank = (r: ItemDraft) => !r.item && !r.waiting && JSON.stringify(r.custom) === r.filled
  && ![r.brand, r.model, r.serial, r.imei, r.vin, r.hin, r.color, r.condition, r.passcode, r.taken, r.wrong].some((v) => v.trim());

export const draftNumber = (r: ItemDraft) => [r.vin, r.hin, r.imei, r.serial, r.taken].map((v) => v.trim()).find(Boolean) || "";

export const draftName = (r: ItemDraft, noun = "Item") => [r.brand, r.model].map((v) => v.trim()).filter(Boolean).join(" ") || r.item?.asset_type || noun;

const plain = (v?: string | null) => (v || "").toUpperCase().replace(/[^\p{L}\p{N}]/gu, "");
const numbers = (r: ItemDraft) => (r.item ? [itemNumber(r.item)] : [r.vin, r.hin, r.imei, r.serial, r.serial.trim() ? "" : r.taken]).map(plain).filter(Boolean);
/** Two rows with one number are one item, however it was typed. The server checks this too. */
export const sameNumber = (a: ItemDraft, b: ItemDraft) => { const has = new Set(numbers(a)); return numbers(b).some((n) => has.has(n)); };
