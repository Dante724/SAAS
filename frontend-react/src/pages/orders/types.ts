export type Order = {
  /** Left to pay; sent only with the To collect filter. */
  owed?: number | null;
  id: string;
  order_number?: string;
  status?: string;
  invoice_status?: string;
  priority?: number;
  total?: number;
  tax?: number;            // the tax inside total, as stored on the job (B4)
  is_estimate?: boolean;
  client_msg_unread?: number;
  checklists_pending?: boolean;
  client?: { id?: string; name?: string; phone?: string } | null;
  device?: { id?: string; brand?: string; model?: string; serial?: string; asset_label?: string; asset_type?: string; color?: string; template_key?: string | null; own_number?: boolean; custom_data?: Record<string, any> | null } | null;
  assigned_to?: { id?: string; name?: string } | null;
  created_at?: string;
  scheduled_for?: string | null;
  due_at?: string | null;
  device_image_url?: string | null;   // needs sign-in: show with AuthedImage
  status_age_hours?: number;
  parts_blocked?: boolean;
  type_id?: string;
};

export function deviceName(d: Order["device"]) {
  if (!d) return "—";
  return [d.brand, d.model].filter(Boolean).join(" ") || d.serial || "—";
}
// Org currency symbol — the React equivalent of legacy `fmt._sym`. MeProvider sets it
// from /api/auth/me at boot; persisted so it's correct on the very first render too.
let _sym = "$";
try { const s = localStorage.getItem("ros_cur_sym"); if (s) _sym = s; } catch { /* ignore */ }
export const currencySymbol = () => _sym;
export function setCurrencySymbol(sym?: string) {
  _sym = sym || "$";
  try { localStorage.setItem("ros_cur_sym", _sym); } catch { /* ignore */ }
}
// F12: the cached symbol belongs to the shop that was signed in. Signing out (or in to another
// shop) drops it, so one shop's ₹ never shows in the next shop's first render.
export function clearCurrencySymbol() {
  _sym = "$";
  try { localStorage.removeItem("ros_cur_sym"); } catch { /* ignore */ }
}
// Display symbol for any ISO 4217 code ("GBP" → "£", "JPY" → "¥", "CHF" → "CHF"), from the
// browser's own currency data; an unknown code shows as itself. No hard-coded short list.
export function symbolFor(code?: string | null): string {
  const c = (code || "").trim().toUpperCase();
  if (!c) return "";
  try {
    const part = new Intl.NumberFormat("en", { style: "currency", currency: c, currencyDisplay: "narrowSymbol" })
      .formatToParts(0).find((p) => p.type === "currency");
    return part?.value || c;
  } catch { return c; }
}
// The symbol for an account kept in `code`; an account with no code is in the shop's currency.
export const accountSymbol = (code?: string | null) => (code ? symbolFor(code) : _sym);
// `sym` overrides the org default — used for per-account multi-currency displays (e.g. CashHub).
// Number grouping follows the user's locale (US/EU/Arabic), never a hardcoded region.
// `cents` always shows two decimals (balances must read 50.50, not 50.5).
export function money(n?: number, sym?: string, cents = false) {
  let loc = "en-US";
  try { const l = localStorage.getItem("ros_lang"); loc = l === "es" ? "es-ES" : l === "ar" ? "ar" : "en-US"; } catch { /* ignore */ }
  const v = n ?? 0;
  const s = sym ?? _sym;
  // The sign goes before the symbol: "−₹135", never "₹-135".
  // Whole amounts stay short ("₹18,000"); an amount with paise or cents always shows both digits
  // ("₹129,959.50", never "₹129,959.5").
  const a = Math.abs(v);
  const two = cents || Math.round(a * 100) % 100 !== 0;
  return `${v < 0 ? "−" : ""}${s}${symbolGap(s)}${a.toLocaleString(loc, two ? { minimumFractionDigits: 2, maximumFractionDigits: 2 } : { maximumFractionDigits: 0 })}`;
}
// Same rule as the backend's format_money: a letter-only symbol longer than one character
// ("CHF", "kr", "AED") reads as a word, so it gets a space: "CHF 1,250", but "$1,250", "R$1,250".
export const symbolGap = (sym?: string | null) => (sym && sym.length > 1 && /^\p{L}+$/u.test(sym) ? " " : "");
