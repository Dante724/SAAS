// What the bar over Stock shows: three places, each with one figure or none. The shop decides which
// figures its staff get, each person which of those they see and where. The server decides what a role may see at all.
import { api } from "../../api/client";

export type FigureId = "low" | "open" | "late" | "worth" | "idle" | "held";
/** The figures that are a filter of the stock list; the other two open Purchase orders. */
export type Side = "low" | "worth" | "idle" | "held";
export type Places = (FigureId | null)[];
export type Bar = {
  show: boolean; places: Places; covered: boolean;
  allowed: FigureId[];                 // what this person's role and the shop leave them
  staff_off: FigureId[] | null;        // what the shop switched off for its staff; null = not theirs to change
};
export const DEFAULT_PLACES: Places = ["low", "open", "worth"];
export const PREF_KEY = "listview:stock-bar";
export const FIGURES: { id: FigureId; label: string; /** for a third of a phone */ short?: string; about: string }[] = [
  { id: "low", label: "Running out", about: "At or under the reorder level" },
  { id: "open", label: "On its way", about: "Purchase orders not received yet" },
  { id: "late", label: "Late orders", about: "Purchase orders past their date" },
  { id: "worth", label: "Stock worth", about: "Only for roles that see purchase prices" },
  { id: "idle", label: "Not sold in 90 days", short: "Not sold", about: "In stock, not sold or used in a job" },
  { id: "held", label: "Reserved for jobs", short: "Reserved", about: "Products kept aside for a job" },
];
export const labelOf = (id: FigureId, short = false) => { const f = FIGURES.find((x) => x.id === id)!; return (short && f.short) || f.label; };

/** The figures in the bar, left to right. Without an answer yet, what everybody has who changed nothing. */
export const shownIn = (bar: Pick<Bar, "show" | "places"> | null | undefined, may: (id: FigureId) => boolean): FigureId[] =>
  bar && !bar.show ? [] : (bar?.places || DEFAULT_PLACES).filter((f): f is FigureId => !!f && may(f));

/** Puts a figure in a place; the one it had moves to where the chosen one was, so none shows twice. */
export function put(places: Places, at: number, id: FigureId | null): Places {
  const from = id ? places.indexOf(id) : -1;
  return places.map((p, i) => (i === at ? id : i === from ? places[at] : p));
}

// The last bar this person had here, so the page is drawn right before the server answers. Each person has their own.
const keyFor = (who: string) => `${PREF_KEY}:${who}`;
export function keptBar(who?: string | null): Bar | null {
  if (!who) return null;
  try { const b = JSON.parse(localStorage.getItem(keyFor(who)) || "null"); return b && Array.isArray(b.places) ? b : null; } catch { return null; }
}
export function keepBar(who: string | null | undefined, bar: Bar) {
  if (who) try { localStorage.setItem(keyFor(who), JSON.stringify(bar)); } catch { /* private mode */ }
}

export const saveMine = (change: Partial<Pick<Bar, "show" | "places" | "covered">>) => api.patch(`/prefs/${encodeURIComponent(PREF_KEY)}`, change);
/** Only the switches that changed, so two people saving together keep each other's. */
export const saveStaff = (staff: Partial<Record<FigureId, boolean>>) => api.put("/inventory/bar", { staff });
