// P3-07: the campaign tags on a booking link (?utm_source=google&utm_campaign=spring), passed on
// with the booking so the shop learns where the customer came from without anyone typing it.
export type Utm = { utm_source?: string; utm_medium?: string; utm_campaign?: string };

const KEYS = ["utm_source", "utm_medium", "utm_campaign"] as const;
const LIMIT: Record<(typeof KEYS)[number], number> = { utm_source: 100, utm_medium: 60, utm_campaign: 120 };

export function utmFrom(search: string): Utm {
  const q = new URLSearchParams(search);
  const out: Utm = {};
  for (const k of KEYS) {
    const v = (q.get(k) || "").trim();
    if (v) out[k] = v.slice(0, LIMIT[k]);
  }
  return out;
}

export const pageUtm = (): Utm => (typeof window === "undefined" ? {} : utmFrom(window.location.search));
