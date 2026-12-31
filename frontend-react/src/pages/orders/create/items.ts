// The items typed in on a new job. One is open in the form at a time, the others are rows.
import { itemNumber, type ItemMatch } from "../../../components/ItemNumberBox";
import { identifierFields, type IdentifierField } from "../../../lib/assetIdentifiers";
import { has, missingRequired, type LayoutItem } from "../../../lib/formLayout";
import type { Terminology } from "../../../lib/useTerminology";

export type ItemDraft = {
  id: string; group: string; brand: string; model: string; serial: string; imei: string; vin: string; hin: string;
  color: string; condition: string; full: number;     // how many times its full form was saved. A number asked for before that no longer counts.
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
  condition: "", full: 0, passcode: "", item: null, taken: "", newOwner: false, custom: {}, filled: "{}", wrong: "", waiting: false });

/** Nothing typed, picked or generated for it yet. */
export const isBlank = (r: ItemDraft) => !r.item && !r.waiting && JSON.stringify(r.custom) === r.filled
  && ![r.brand, r.model, r.serial, r.imei, r.vin, r.hin, r.color, r.condition, r.passcode, r.taken, r.wrong].some((v) => v.trim());

export const draftNumber = (r: ItemDraft) => [r.vin, r.hin, r.imei, r.serial, r.taken].map((v) => v.trim()).find(Boolean) || "";

export const draftName = (r: ItemDraft, noun = "Item") => [r.brand, r.model].map((v) => v.trim()).filter(Boolean).join(" ") || r.item?.asset_type || noun;

const plain = (v?: string | null) => (v || "").toUpperCase().replace(/[^\p{L}\p{N}]/gu, "");
const numbers = (r: ItemDraft) => (r.item ? [itemNumber(r.item)] : [r.vin, r.hin, r.imei, r.serial, r.serial.trim() ? "" : r.taken]).map(plain).filter(Boolean);
/** Two rows with one number are one item, however it was typed. The server checks this too. */
export const sameNumber = (a: ItemDraft, b: ItemDraft) => { const has = new Set(numbers(a)); return numbers(b).some((n) => has.has(n)); };

/** The numbers an item of this group can have, the one it is known by first: a phone's IMEI, a boat's HIN. */
export const numberFields = (term: Terminology, group: string): IdentifierField[] => {
  const rule = term.groups.find((g) => g.label === group)?.identifier || term.identifier;
  return identifierFields(rule?.allowed, rule?.primary);
};

/** Another group can use another kind of number: what was typed moves with the box. */
export function inGroup(r: ItemDraft, term: Terminology, from: string, to: string): Partial<ItemDraft> {
  const was = numberFields(term, from)[0].kind, now = numberFields(term, to)[0].kind;
  return { group: to, ...(was !== now && r[was] && !r[now] ? { [now]: r[was], [was]: "" } : {}) };
}

/** An item on a job always has a number: its own, or one Tekly gives. */
export const numberProblem = (r: ItemDraft, box: IdentifierField) =>
  (r.item || draftNumber(r) ? null : `Enter the ${box.kind === "serial" ? box.label.toLowerCase() : box.label}, or tap Generate if it has none`);

/** What the shop's item form (Settings, Forms) requires and this new item lacks, and the first field of it. */
export function shopNeeds(layout: LayoutItem[] | null, r: ItemDraft): { text: string; key: string } | null {
  if (r.item) return null;
  const filled = { condition: has(r.condition), brand: has(r.brand), model: has(r.model), color: has(r.color) };
  const fields = (layout || []).filter((i) => !i.field?.locked_code);     // the unlock code has a field of its own
  const text = missingRequired(fields, filled, r.custom);
  const first = text && fields.find((i) => missingRequired([i], filled, r.custom));
  return text && first ? { text, key: first.kind === "system" ? first.key : first.ref } : null;
}

/** One item as the server takes it. */
export function itemBody(r: ItemDraft, group: string | null, owner: boolean) {
  const own = r.serial.trim() ? "" : r.taken;
  return {
    device_id: r.item?.id || null,
    ...(r.item && r.newOwner && owner ? { asset_new_owner: true } : {}),
    ...(!r.item && group ? { asset_type: group } : {}),
    ...(!r.item && own ? { asset_generate: true } : {}),
    asset_brand: r.brand || null, asset_model: r.model || null, asset_serial: r.serial || own || null,
    asset_imei: r.imei || null, asset_vin: r.vin || null, asset_hin: r.hin || null,
    asset_color: r.color || null, asset_condition: r.condition || null,
    asset_custom_data: group ? r.custom : {},
    ...(r.passcode.trim() ? { device_passcode: r.passcode.trim() } : {}),
  };
}

/** The details its full form added, for the line beside "More details": what the short form doesn't show. */
export const extras = (r: ItemDraft, shown: IdentifierField["kind"]) => [
  r.condition, r.color, ...(["imei", "serial", "vin", "hin"] as const).filter((k) => k !== shown).map((k) => r[k]),
  ...(JSON.stringify(r.custom) === r.filled ? [] : Object.values(r.custom).flat()).filter((v) => typeof v === "string"),
].map((v) => String(v).trim()).filter(Boolean).join(", ");
