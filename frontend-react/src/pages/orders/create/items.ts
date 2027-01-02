// The items typed in on a new job. One is open in the form at a time, the others are rows.
import { useEffect, useRef } from "react";
import { itemNumber, type ItemMatch } from "../../../components/ItemNumberBox";
import { api } from "../../../api/client";
import { itemIdentifiers, type IdentifierField } from "../../../lib/assetIdentifiers";
import { isVisible } from "../../../components/CustomFields";
import { has, missingRequired, type LayoutItem } from "../../../lib/formLayout";
import type { ItemForm } from "../../../lib/itemForm";
import type { Terminology } from "../../../lib/useTerminology";

export type ItemDraft = {
  id: string; group: string; brand: string; model: string; serial: string; imei: string; vin: string; hin: string;
  color: string; condition: string; full: number;     // how many times its full form was saved. A number asked for before that no longer counts.
  passcode: string;                 // its unlock code, so the bench can test it. Stored locked on the item.
  item: ItemMatch | null;           // one the shop already has, picked in the number box
  taken: string;                    // the number Teckli gave an item without one (Generate)
  newOwner: boolean;
  custom: Record<string, any>;      // the shop's own item fields
  filled: string;                   // what the shop's rules filled in there, so it isn't taken for typing
  wrong: string;
  waiting: boolean;                 // Generate was tapped and its number is on the way
  before: ItemDraft | null;         // how it was before its full form was closed without saving, for Discard
};

let made = 0;
export const blankItem = (): ItemDraft => ({ id: `item-${++made}`, group: "", brand: "", model: "", serial: "", imei: "", vin: "", hin: "", color: "",
  condition: "", full: 0, passcode: "", item: null, taken: "", newOwner: false, custom: {}, filled: "{}", wrong: "", waiting: false, before: null });

/** Nothing typed, picked or generated for it yet. Where items carry no number (`own`), choosing a group is saying what it is. */
export const isBlank = (r: ItemDraft, own = false) => !r.item && !r.waiting && !(own && r.group) && JSON.stringify(r.custom) === r.filled
  && ![r.brand, r.model, r.serial, r.imei, r.vin, r.hin, r.color, r.condition, r.passcode, r.taken, r.wrong].some((v) => v.trim());

/** What the shop's rules fill in on a new item. */
export const itemDefaults = () => api.get<{ values?: Record<string, any> }>("/forms/autofill?entity=device").then((r) => r.values || {});
/** A new item with them, unless its own fields were touched. */
export const withDefaults = (r: ItemDraft, v: Record<string, any>): ItemDraft =>
  (!r.item && r.filled === "{}" && !Object.keys(r.custom).length ? { ...r, custom: { ...v }, filled: JSON.stringify(v) } : r);

const PARTS = ["group", "brand", "model", "serial", "imei", "vin", "hin", "color", "condition", "passcode", "taken"] as const;
/** What an item is known by: its own numbers, or the one Tekly gave. */
export const NUMBERS = ["serial", "imei", "vin", "hin", "taken"] as const;
const differs = (a: any, b: any) => JSON.stringify(a || "") !== JSON.stringify(b || "");
/** The full form was closed without Add or Save: what was typed there still goes on the item. `began` is how
 *  the form started, so a field it didn't touch stays as the short form has it now. */
export function closed(r: ItemDraft, began: ItemDraft, d: ItemDraft): ItemDraft {
  if (r.item) return r;
  const out: any = { ...r, custom: { ...r.custom } };
  let from = began.custom;
  if (r.filled === "{}" && d.filled !== "{}") { from = { ...JSON.parse(d.filled), ...from }; out.custom = { ...JSON.parse(d.filled), ...r.custom }; out.filled = d.filled; }     // filled in by the shop's rules while the form was open
  const before: ItemDraft = r.before || { ...out, custom: { ...out.custom } };
  let changed = false;
  // An item found there and not used is let go, and so is the number it was looked up by.
  for (const k of PARTS) if (differs(d[k], began[k]) && !(d.item && (NUMBERS as readonly string[]).includes(k))) { out[k] = d[k]; changed = true; }
  for (const k of new Set([...Object.keys(d.custom), ...Object.keys(from)])) if (differs(d.custom[k], from[k])) { out.custom[k] = d.custom[k]; changed = true; }
  if (!d.item && r.taken !== began.taken) for (const k of NUMBERS) out[k] = d[k];     // a generated number came while it was open: the form took it, or has its own
  return changed ? { ...out, before, full: r.full + 1 } : out;
}
/** The shop's own fields as the form shows them: one a "show when" rule hides is not part of the item, whatever it holds. */
export const shownCustom = (custom: Record<string, any>, layout: LayoutItem[] | null): Record<string, any> =>
  Object.fromEntries(Object.entries(custom).filter(([k]) => { const f = layout?.find((i) => i.kind === "custom" && i.key === k)?.field; return !f || isVisible(f, custom); }));
/** What `closed` put on the item that the short form has no box for, by name. */
export function alsoSaved(r: ItemDraft, fields: IdentifierField[], layout: LayoutItem[] | null, form?: ItemForm | null): string[] {
  const { before } = r;
  if (!before || r.item) return [];
  const names = [...fields.slice(1).filter((f) => r[f.kind].trim() && differs(r[f.kind], before[f.kind])).map((f) => f.label),
    r.condition && differs(r.condition, before.condition) && "Condition", r.color.trim() && differs(r.color, before.color) && "Color",
    ...Object.keys(shownCustom(r.custom, layout)).filter((k) => has(r.custom[k]) && r.custom[k] !== false && differs(r.custom[k], before.custom[k]))
      .map((k) => layout?.find((i) => i.kind === "custom" && i.key === k)?.label || form?.fields.find((f) => f.key === k)?.label || "Other details")];
  return [...new Set(names.filter((n): n is string => !!n))];
}
/** Discard: those go back to what they were. The boxes on the short form keep what they show. */
export const discarded = (r: ItemDraft, fields: IdentifierField[]): Partial<ItemDraft> => (r.before ? {
  ...Object.fromEntries(fields.slice(1).map((f) => [f.kind, r.before![f.kind]])),
  condition: r.before.condition, color: r.before.color, custom: r.before.custom, before: null } : {});

export const draftNumber = (r: ItemDraft) => [r.vin, r.hin, r.imei, r.serial, r.taken].map((v) => v.trim()).find(Boolean) || "";

export const draftName = (r: ItemDraft, noun = "Item") => [r.brand, r.model].map((v) => v.trim()).filter(Boolean).join(" ") || r.item?.asset_type || noun;

const plain = (v?: string | null) => (v || "").toUpperCase().replace(/[^\p{L}\p{N}]/gu, "");
const numbers = (r: ItemDraft) => (r.item ? [itemNumber(r.item)] : [r.vin, r.hin, r.imei, r.serial, r.serial.trim() ? "" : r.taken]).map(plain).filter(Boolean);
/** Two rows with one number are one item, however it was typed. The server checks this too. */
export const sameNumber = (a: ItemDraft, b: ItemDraft) => { const has = new Set(numbers(a)); return numbers(b).some((n) => has.has(n)); };

/** The numbers an item of this group can have, the one it is known by first: a phone's IMEI, a boat's HIN. */
export const numberFields = (term: Terminology, group: string): IdentifierField[] => {
  const rule = term.groups.find((g) => g.label === group)?.identifier || term.identifier;
  return itemIdentifiers(term.identifier?.own ? term.identifier : rule, term.asset);
};

/** Another group can use another kind of number: what was typed moves with the box. */
export function inGroup(r: ItemDraft, term: Terminology, from: string, to: string): Partial<ItemDraft> {
  const was = numberFields(term, from)[0].kind, now = numberFields(term, to)[0].kind;
  return { group: to, ...(was !== now && r[was] && !r[now] ? { [now]: r[was], [was]: "" } : {}) };
}

/** The number box can change its kind under what was typed: another group or job type, or the shop's wording
 *  arriving after the first key. The number moves with it, never left where no box shows it. */
export function useNumberMoves(r: ItemDraft, kind: IdentifierField["kind"], set: (p: Partial<ItemDraft>) => void) {
  const shown = useRef({ id: r.id, kind });
  useEffect(() => {
    const was = shown.current;
    shown.current = { id: r.id, kind };
    if (was.id === r.id && was.kind !== kind && r[was.kind] && !r[kind]) set({ [kind]: r[was.kind], [was.kind]: "" });
  }, [r.id, kind]);   // eslint-disable-line react-hooks/exhaustive-deps
}

/** An item on a job always has a number: its own, or one Teckli gives. Where items carry none, it is given on saving. */
export const numberProblem = (r: ItemDraft, box: IdentifierField) =>
  (r.item || box.own || draftNumber(r) ? null : `Enter the ${box.kind === "serial" ? box.label.toLowerCase() : box.label}, or tap Generate if it has none`);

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
export function itemBody(r: ItemDraft, group: string | null, owner: boolean, layout: LayoutItem[] | null, ownNumbers = false) {
  const own = r.serial.trim() ? "" : r.taken;
  return {
    device_id: r.item?.id || null,
    ...(r.item && r.newOwner && owner ? { asset_new_owner: true } : {}),
    ...(!r.item && group ? { asset_type: group } : {}),
    ...(!r.item && (own || (ownNumbers && !draftNumber(r))) ? { asset_generate: true } : {}),
    asset_brand: r.brand || null, asset_model: r.model || null, asset_serial: r.serial || own || null,
    asset_imei: r.imei || null, asset_vin: r.vin || null, asset_hin: r.hin || null,
    asset_color: r.color || null, asset_condition: r.condition || null,
    asset_custom_data: group ? shownCustom(r.custom, layout) : {},
    ...(r.passcode.trim() ? { device_passcode: r.passcode.trim() } : {}),
  };
}

/** The details its full form added, for the line beside "More details": what the short form doesn't show. */
export const extras = (r: ItemDraft, shown: IdentifierField["kind"], layout: LayoutItem[] | null) => [
  r.condition, r.color, ...(["imei", "serial", "vin", "hin"] as const).filter((k) => k !== shown).map((k) => r[k]),
  ...(JSON.stringify(r.custom) === r.filled ? [] : Object.values(shownCustom(r.custom, layout)).flat()).filter((v) => typeof v === "string"),
].map((v) => String(v).trim()).filter(Boolean).join(", ");
