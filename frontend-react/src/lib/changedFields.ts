// A form's save payload: only the fields that were loaded from the server and then changed.
// A field the server didn't send (an older API, or one hidden from this role) is never written
// back, so it can't be blanked by a save.
const same = (a: unknown, b: unknown) => JSON.stringify(a ?? null) === JSON.stringify(b ?? null);

export function changedFields(before: Record<string, unknown>, after: Record<string, unknown>,
  loaded: ReadonlySet<string>): Record<string, unknown> {
  const out: Record<string, unknown> = {};
  for (const k of Object.keys(after)) {
    if (loaded.has(k) && !same(before[k], after[k])) out[k] = after[k];
  }
  return out;
}

// What the server returns empty, with client_info_hidden, to a role without "View the client info"
// (backend/routers/clients.py HIDDEN_WITHOUT_INFO).
export const CLIENT_INFO_FIELDS = [
  "phone", "email", "address", "addr_street", "addr_city", "addr_region", "addr_postcode", "addr_country",
  "birthday", "notes", "tax_id", "reg_no", "billing_address", "balance", "discount_card",
  "disc_services_mode", "disc_services_value", "disc_services_price_type_id",
  "disc_materials_mode", "disc_materials_value", "disc_materials_price_type_id", "custom_data",
] as const;

/** The fields a contact record really carries: present in the response and not hidden from this role. */
export function loadedClientFields(r: Record<string, unknown>): Set<string> {
  const hidden = r.client_info_hidden ? new Set<string>(CLIENT_INFO_FIELDS) : new Set<string>();
  return new Set(Object.keys(r).filter((k) => r[k] !== undefined && !hidden.has(k)));
}
