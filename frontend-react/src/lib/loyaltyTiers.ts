import { humanize } from "./humanize";

// The loyalty tiers a person can pick (the server accepts these, any case). One list for the
// new-client form and the customer drawer.
export const TIERS: [string, string][] = [["standard", "Standard"], ["silver", "Silver"], ["gold", "Gold"], ["vip", "VIP"]];

/** A stored tier as the picker's value: a known one without case; anything else as it is. */
export function tierValue(raw?: string | null): string {
  const t = (raw || "").trim();
  const k = t.toLowerCase();
  return TIERS.some(([v]) => v === k) ? k : t || "standard";
}

/** The choices, plus the current value when it isn't one of them (an older or imported tier),
 *  so the picker shows what's saved instead of "Standard". */
export function tierOptions(current?: string | null): [string, string][] {
  return !current || TIERS.some(([v]) => v === current) ? TIERS : [...TIERS, [current, humanize(current)]];
}
