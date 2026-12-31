// A line of a job: work or a part, on its own or inside a kit.
export type Line = {
  id: string; kind?: string; line_type?: string; ref_id?: string | null; description?: string; qty?: number; unit_price?: number; discount?: number; discount_type?: string;
  technician_id?: string | null; work_share?: number; booked_hours?: number; co_technicians?: { employee_id: string; share: number }[];
  total?: number; in_stock?: boolean; order_item_id?: string | null; bins?: string[]; membership_id?: string | null; pending_stock?: number;
  bundle_group_id?: string | null; bundle_name?: string | null; bundle_print_mode?: string | null; bundle_price_locked?: number | null; bundle_qty?: number | null;
};

const kindOf = (l: Line) => (l.kind || l.line_type || "item").toLowerCase();
const typeOf = (l: Line) => (l.line_type || "").toLowerCase();

/** Parts are products; a one-off line is what it was added as. */
export const isPart = (l: Line) => {
  const k = kindOf(l);
  return k.includes("prod") || k.includes("part") || (!k.includes("serv") && typeOf(l) === "part");
};
export const isPlanFee = (l: Line) => l.kind === "membership";
/** Work someone does, so it has a technician, booked hours and a clock. */
export const isLabour = (l: Line) => !isPlanFee(l) && [kindOf(l), typeOf(l)].some((k) => k.includes("serv") || k.includes("lab"));

// A line inside its kit is stored as "Screen replacement labour (Screen Replacement Kit)". Under the
// kit's header the suffix only repeats the header, so the row shows it without. Display only: the
// description itself (API, prints, screen-reader names, "By technician") keeps the full name.
export function displayName(description: string, kitName?: string | null): string {
  if (!kitName) return description;
  const suffix = ` (${kitName})`;
  return description.endsWith(suffix) && description.length > suffix.length ? description.slice(0, -suffix.length) : description;
}

/** Hours in words: "1 h", "30 min", "1 h 30 min". */
export function hoursText(hours: number): string {
  const min = Math.round(hours * 60);
  const h = Math.floor(min / 60), m = min % 60;
  return [h ? `${h} h` : "", m || !h ? `${m} min` : ""].filter(Boolean).join(" ");
}
