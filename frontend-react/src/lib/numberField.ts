// Shared handling for the small number and money boxes on jobs, invoices and the till.
//
// Two everyday-typing bugs this fixes:
//   - A money box that shows "0" turned a typed 45 into 450: clicking in the middle of the "0"
//     left the caret before it, so the digits were prepended. Selecting the whole field on focus
//     means the first digit replaces the 0 (the behaviour Orderry's number boxes have).
//   - A line quantity typed as "1.5" was saved as 15, and an existing 1.5 rounded to 2, because the
//     keystroke filter dropped the "." and Done rounded. readQtyInput keeps the decimal.

// Select the field's contents when it gains focus, so the first digit replaces a leading 0 instead
// of being prepended to it. Safe on <input type="number">: select() is allowed there.
export function selectOnFocus(e: { currentTarget: { select: () => void } }) {
  try { e.currentTarget.select(); } catch { /* some inputs (e.g. number) may refuse; harmless */ }
}

// Keep only what belongs in a quantity as it is typed: digits and a single decimal point. Crucially
// the "." is kept (the old filter stripped every non-digit, turning "1.5" into "15").
export function sanitizeQtyKeystroke(raw: string): string {
  const cleaned = String(raw ?? "").replace(/[^\d.]/g, "");
  const dot = cleaned.indexOf(".");
  if (dot === -1) return cleaned;
  // keep the first "." only
  return cleaned.slice(0, dot + 1) + cleaned.slice(dot + 1).replace(/\./g, "");
}

// Read a typed quantity. Decimals are preserved (1.5 stays 1.5); unreadable input is null so the
// caller can keep the old value rather than save a different one. Rounded to 3 places to avoid
// floating-point dust, which still keeps halves and quarters exact.
export function readQtyInput(raw: string | null | undefined): number | null {
  const s = String(raw ?? "").trim();
  if (!s || !/^\d*\.?\d+$|^\d+\.?\d*$/.test(s)) return null;
  const n = Number(s);
  if (!Number.isFinite(n)) return null;
  return Math.round(n * 1000) / 1000;
}
