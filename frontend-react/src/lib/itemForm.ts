// Trades that bring their own item form (appliances, garments, watches and clocks, jewelry): the extra
// fields their items have, other names for Brand / Model / Color, and examples for the boxes. Every
// other shop has no such form, and then all of these give the app's standard wording back.
// The server owns the content (services/industry.py item_form).
import { useEffect, useState } from "react";
import { api } from "../api/client";
import { useTerminology, type IdentifierRule, type Terminology } from "./useTerminology";
import type { LayoutItem } from "./formLayout";

export type TradeField = { key: string; label: string; type: string; options?: string[]; section?: string; example?: string; groups: string[] };
export type ItemForm = { fields: TradeField[]; labels: Record<string, string>; passcode_groups: string[]; examples: Record<string, string>; /** one-tap words in the phone app */ problems?: string[]; marks?: string[] };

/** A built-in field's name on this trade's form: a garment's Model is its Description. */
export const fieldName = (form: ItemForm | null | undefined, key: string, usual: string) => form?.labels[key] || usual;
/** What a box shows as an example, in this trade's words. */
export const example = (form: ItemForm | null | undefined, key: string, usual: string) => (form ? form.examples[key] || "" : usual);
/** Whether an item of this group can have an unlock code: a smartwatch does, a shirt doesn't. */
export const hasPasscode = (form: ItemForm | null | undefined, group: string | null | undefined) => !form || form.passcode_groups.includes(group || "");

const filled = (v: unknown) => v !== undefined && v !== null && String(v).trim() !== "";
const same = (s: string) => s.trim().toLowerCase();
/** The trade's fields for one item: those that suit its group, plus any other that holds something, so nothing
 *  saved is out of sight. One the shop already added itself (`layout`) is left to the shop's own. */
export function tradeFields(form: ItemForm | null | undefined, group: string | null | undefined, values: Record<string, any> | undefined, layout: LayoutItem[] | null): TradeField[] {
  if (!form) return [];
  const own = (layout || []).filter((i) => i.kind === "custom" && i.visible);
  const known = form.fields.some((f) => f.groups.includes(group || ""));
  return form.fields.filter((f) => !own.some((i) => i.key === f.key || same(i.label) === same(f.label))
    && (!f.groups.length || !known || f.groups.includes(group || "") || filled(values?.[f.key])));
}

const seen = new Map<string, Promise<Terminology>>();
const describe = (key: string, usual: Terminology) => {
  if (!seen.has(key)) seen.set(key, api.get<any>(`/settings/industry-template/describe?template_key=${encodeURIComponent(key)}`).then((d) => ({
    ...usual, key, form: (d?.item_form as ItemForm) || null, groups: Array.isArray(d?.groups) ? d.groups : [], asset: d?.asset_label || usual.asset,
    assets: d?.asset_label_plural || usual.assets, identifier: (d?.identifier as IdentifierRule) || usual.identifier })).catch((e) => { seen.delete(key); throw e; }));
  return seen.get(key)!;
};

/** The wording and fields an item on file is shown with: its own trade's, also after the shop moved to another.
 *  One that was never given a trade follows the shop. */
export function useItemTerms(templateKey: string | null | undefined): Terminology {
  const shop = useTerminology();
  const own = templateKey && templateKey !== "general" && templateKey !== shop.key ? templateKey : "";
  const [other, setOther] = useState<Terminology | null>(null);
  useEffect(() => {
    if (!own) return;
    let live = true;
    describe(own, shop).then((t) => { if (live) setOther(t); }).catch(() => { /* silent: the standard form still works */ });
    return () => { live = false; };
  }, [own]);   // eslint-disable-line react-hooks/exhaustive-deps
  if (!own) return shop;
  // The app's standard templates share one form, so only a trade's own changes anything here.
  if (other?.key === own) return other.form ? other : { ...shop, form: null };
  return { ...shop, form: null };
}
