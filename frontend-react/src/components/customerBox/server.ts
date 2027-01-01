// What the customer box asks a server for. The box itself never calls the API, so the open job,
// the create form and the tests each hand it their own answers.
import { api, ApiError, idempotencyKey } from "../../api/client";
import { isVisible } from "../CustomFields";
import { addressPayload, hasParts } from "../AddressFields";
import type { LayoutItem } from "../../lib/formLayout";

export type Customer = { id: string; name: string; phone?: string | null; email?: string | null };
export type Hit = Customer & { order_count?: number | null; devices?: { brand?: string | null; model?: string | null }[] };
export type NewCustomer = { name: string; phone: string; email: string };
/** The full contact form, left without adding: its fields, what the shop's rules filled in there, and by
 *  name what was typed beyond the quick fields and all that is filled in. */
export type FullDraft = { form: Record<string, any>; auto: Record<string, any> | null; typed: string[]; has: string[] };
/** Someone being added. Every form and button that sends them uses the same `key`, so the server knows
 *  them again when a reply was lost: they stay one contact, with what was typed since. `sent` is the
 *  last request and its Idempotency-Key. `saved`: in Contacts, or maybe (the reply was lost). `last`:
 *  the name and number last sent. */
export type Person = { key: string; sent: { sig: string; key: string } | null; saved?: "yes" | "maybe"; last?: { name: string; phone: string } };
export const newPerson = (): Person => ({ key: idempotencyKey(), sent: null, saved: undefined, last: undefined });
/** The reply never came or the server broke off: they may be saved. */
export const maybeSaved = (p: Person, e: unknown) => { const { status } = refusalOf(e); if (!p.saved && (!status || status >= 500)) p.saved = "maybe"; };
export type PhoneOwner = { match: { id: string; name: string; phone?: string | null } | null; in_use: boolean };

export type Needs = { email: boolean; more: string[] };

export type ContactsServer = {
  search: (q: string) => Promise<Hit[]>;
  byPhone: (phone: string) => Promise<PhoneOwner>;
  /** `full`: what was typed in the full form, saved with the quick fields. */
  create: (c: NewCustomer, person: Person, full?: FullDraft["form"]) => Promise<Customer>;
  /** What the shop's contact form asks for beyond a name and phone: the email, and fields only the full form has. */
  needs?: () => Promise<Needs>;
};

export type OpenTarget = "billing" | "work";
export type Block = { code: string; message: string; open?: OpenTarget | null };
export type ChangeCheck = {
  from: { id: string; name: string } | null;
  to: { id: string; name: string } | null;
  blocked: Block | null;
  warnings: { code: string; message: string }[];
  items: { label: string; count: number } | null;
};

/** The job the box sits on. Without one (the create form) a pick is simply handed back. */
export type JobLink = {
  check: (clientId?: string) => Promise<ChangeCheck>;
  attach: (clientId: string, moveItems: boolean) => Promise<void>;
  isStale: (e: unknown) => boolean;
};

/** A contact as the server takes it: the quick fields, and the rest of the full form when there is any. */
export const contactBody = (c: NewCustomer, f: FullDraft["form"] | undefined, person: Person) => {
  // One of the two corrected is the same person; another name with another number is the next one.
  if (person.last?.phone && c.phone && person.last.phone !== c.phone && person.last.name !== c.name) Object.assign(person, newPerson());
  person.last = { name: c.name, phone: c.phone };
  return {
  add_key: person.key,
  name: c.name, client_type: f?.client_type || "person", phone: c.phone || null, email: c.email || null,
  ...(f ? { ...(hasParts(f) ? addressPayload(f) : {}), source: f.source || null, loyalty_tier: f.loyalty_tier, discount_card: f.discount_card || null,
    notes: f.notes || null, custom_data: f.custom_data || {}, currency_code: f.currency_code || null } : {}),
  };
};

export async function addContact(c: NewCustomer, f: FullDraft["form"] | undefined, person: Person): Promise<Customer> {
  const body = contactBody(c, f, person), sig = JSON.stringify(body);
  if (person.sent?.sig !== sig) person.sent = { sig, key: idempotencyKey() };
  const r = await api.postOnce<{ id: string; name?: string; phone?: string | null; email?: string | null }>("/clients", body, person.sent.key)
    .catch((e) => { maybeSaved(person, e); throw e; });
  person.saved = "yes";
  // The reply names only the contact, and the rest is what was just typed, unless it says otherwise.
  return { id: r.id, name: r.name || c.name, phone: (r.phone === undefined ? c.phone : r.phone) || null, email: (r.email === undefined ? c.email : r.email) || null };
}

export const contactsServer: ContactsServer = {
  search: (q) => api.get<{ items: Hit[] }>(`/clients?limit=6&search=${encodeURIComponent(q)}`).then((r) => r.items || []),
  byPhone: (phone) => api.get<PhoneOwner>(`/clients/by-phone?phone=${encodeURIComponent(phone)}`),
  needs: async () => {
    const must = (await api.get<{ items?: LayoutItem[] }>("/forms/layout?form=client")).items?.filter((i) => i.visible && i.required) || [];
    return { email: must.some((i) => i.kind === "system" && i.key === "email"),
      more: must.filter((i) => (i.kind === "system" ? !HERE.includes(i.key) : i.kind === "custom" && i.field && i.field.field_type !== "bool" && isVisible(i.field, {}))).map((i) => i.label) };
  },
  create: (c, person, full) => addContact(c, full, person),
};

const HERE = ["phone", "email", "loyalty_tier"];     // in the quick fields, or always filled in

export type Refusal = { status: number; code?: string; message: string; open?: OpenTarget | null; existingId?: string; existingName?: string; about?: string; /** which of the job's items it is about, from 0 */ item?: number };

/** A server refusal as the box needs it: the sentence, and what the server said to do about it. */
export function refusalOf(e: unknown): Refusal {
  const status = e instanceof ApiError ? e.status : 0;
  const message = (e as any)?.message || "";
  let d: any = null;
  try { d = JSON.parse((e as any)?.body || "null")?.detail; } catch { /* not JSON */ }
  if (!d || typeof d !== "object" || Array.isArray(d)) return { status, message };
  return { status, message: d.message || message, code: d.code, open: d.open ?? null, existingId: d.existing_id, existingName: d.existing_name, about: d.about, item: d.item };
}
