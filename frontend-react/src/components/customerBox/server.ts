// What the customer box asks a server for. The box itself never calls the API, so the open job,
// the create form and the tests each hand it their own answers.
import { api, ApiError } from "../../api/client";
import { isVisible } from "../CustomFields";
import type { LayoutItem } from "../../lib/formLayout";

export type Customer = { id: string; name: string; phone?: string | null; email?: string | null };
export type Hit = Customer & { order_count?: number | null; devices?: { brand?: string | null; model?: string | null }[] };
export type NewCustomer = { name: string; phone: string; email: string };
export type PhoneOwner = { match: { id: string; name: string; phone?: string | null } | null; in_use: boolean };

export type Needs = { email: boolean; more: string[] };

export type ContactsServer = {
  search: (q: string) => Promise<Hit[]>;
  byPhone: (phone: string) => Promise<PhoneOwner>;
  /** `key` is sent as the Idempotency-Key, so a repeat of the same add answers with the first contact. */
  create: (c: NewCustomer, key: string) => Promise<Customer>;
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

export const contactsServer: ContactsServer = {
  search: (q) => api.get<{ items: Hit[] }>(`/clients?limit=6&search=${encodeURIComponent(q)}`).then((r) => r.items || []),
  byPhone: (phone) => api.get<PhoneOwner>(`/clients/by-phone?phone=${encodeURIComponent(phone)}`),
  needs: async () => {
    const must = (await api.get<{ items?: LayoutItem[] }>("/forms/layout?form=client")).items?.filter((i) => i.visible && i.required) || [];
    return { email: must.some((i) => i.kind === "system" && i.key === "email"),
      more: must.filter((i) => (i.kind === "system" ? !HERE.includes(i.key) : i.kind === "custom" && i.field && i.field.field_type !== "bool" && isVisible(i.field, {}))).map((i) => i.label) };
  },
  create: async (c, key) => {
    const r = await api.postOnce<{ id: string; name?: string }>("/clients",
      { name: c.name, client_type: "person", phone: c.phone, email: c.email || null }, key);
    // The reply names only the contact; the rest is what was just typed.
    return { id: r.id, name: r.name || c.name, phone: c.phone, email: c.email || null };
  },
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
