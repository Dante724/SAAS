// Each person's own Home: which blocks show, in what order, which tab and period it opens on,
// and what they snoozed in Needs you. Kept on the server (prefs "listview:home") so it follows
// them to another computer, with a local copy for an instant first paint.
import { api } from "../../api/client";
import { fromShopWall, shopToday } from "../../lib/shopTime";
import type { FeedItem, Period, TabId } from "./types";

export const PREF_KEY = "listview:home";
export type Snooze = { until: string; count: number } | { never: true };
export type Layout = { v: 1; hidden?: string[]; shown?: string[]; order?: string[]; tab?: TabId | "mine"; period?: Period; snooze?: Record<string, Snooze> };

export type BlockDef = { id: string; label: string; tab: TabId | "mine"; extra?: boolean; always?: boolean; ownerOnly?: boolean };
// `extra` blocks are off until switched on; `always` can't be switched off.
export const BLOCKS: BlockDef[] = [
  { id: "sentence", label: "The sentence", tab: "overview" },
  { id: "chart", label: "Chart", tab: "overview" },
  { id: "needs", label: "Needs you", tab: "overview", always: true },
  { id: "performance", label: "Performance circles", tab: "overview" },
  { id: "figures", label: "Figures", tab: "overview" },
  { id: "urgent", label: "Urgent", tab: "overview", extra: true },
  { id: "accounts", label: "In your accounts", tab: "overview", extra: true },
  { id: "stages", label: "Open jobs by stage", tab: "overview", extra: true },
  { id: "technicians", label: "Technicians", tab: "overview", extra: true },
  { id: "profit", label: "Profit", tab: "business" },
  { id: "types", label: "Sales by type", tab: "business" },
  { id: "owed", label: "Money owed", tab: "business" },
  { id: "estimates", label: "Estimates", tab: "business" },
  { id: "top_services", label: "Top services", tab: "business", extra: true },
  { id: "jobs", label: "Jobs in and finished", tab: "business", extra: true },
  { id: "team_table", label: "Technicians table", tab: "team" },
  { id: "repair_time", label: "Repair time", tab: "team" },
  { id: "held_up", label: "What holds jobs up", tab: "team" },
  { id: "hours_weeks", label: "Hours by week", tab: "team", extra: true },
  { id: "my_jobs", label: "My jobs today", tab: "mine" },
  { id: "my_rings", label: "My rings", tab: "mine" },
  { id: "my_chart", label: "Jobs I finished", tab: "mine" },
];
const PERIODS: Period[] = ["today", "7d", "30d", "month", "custom"];

/** Anything odd in a saved layout is dropped, so a bad value can never break Home. */
export function cleanLayout(raw: unknown): Layout {
  const r = (raw && typeof raw === "object" ? raw : {}) as Record<string, unknown>;
  const ids = (v: unknown) => (Array.isArray(v) ? [...new Set(v.filter((x): x is string => typeof x === "string" && BLOCKS.some((b) => b.id === x)))] : undefined);
  const snooze: Record<string, Snooze> = {};
  if (r.snooze && typeof r.snooze === "object") for (const [k, v] of Object.entries(r.snooze as Record<string, any>)) {
    if (v?.never === true) snooze[k] = { never: true };
    else if (typeof v?.until === "string" && !Number.isNaN(Date.parse(v.until))) snooze[k] = { until: v.until, count: Number(v.count) || 0 };
  }
  return {
    v: 1, hidden: ids(r.hidden), shown: ids(r.shown), order: ids(r.order),
    tab: (["overview", "business", "team", "mine"] as const).find((t) => t === r.tab),
    period: PERIODS.find((p) => p === r.period && p !== "custom"),
    snooze: Object.keys(snooze).length ? snooze : undefined,
  };
}
// The copy kept in this browser belongs to one person: the next person to sign in here must not
// start on someone else's tab, period or snoozes. Without a person there is no copy at all.
const keyFor = (who: string) => `${PREF_KEY}:${who}`;
export function cachedLayout(who?: string | null): Layout {
  try { localStorage.removeItem(PREF_KEY); } catch { /* the old copy, which belonged to nobody */ }
  if (!who) return { v: 1 };
  try { const s = localStorage.getItem(keyFor(who)); if (s) return cleanLayout(JSON.parse(s)); } catch { /* no saved copy */ }
  return { v: 1 };
}
const keep = (l: Layout, who?: string | null) => { if (who) try { localStorage.setItem(keyFor(who), JSON.stringify(l)); } catch { /* private mode */ } };
export async function loadLayout(who?: string | null): Promise<Layout> {
  const r = await api.get<{ value?: unknown }>(`/prefs/${encodeURIComponent(PREF_KEY)}`);
  const l = cleanLayout(r?.value);
  keep(l, who);
  return l;
}
/** One change to the saved layout, as the server merges it (PATCH): only the lines named are
 *  touched, so another tab or another device keeps what it saved meanwhile. null puts a line back
 *  to its default (or brings a snoozed row back). `until: "tomorrow"` is 06:00 tomorrow on the
 *  shop's clock, worked out by the server. */
export type LayoutPatch = Partial<Record<"hidden" | "shown" | "order", string[]>> & { tab?: Layout["tab"] | null; period?: Period | null; snooze?: Record<string, Snooze | { until: "tomorrow"; count: number } | null> };
/** Sends one change and returns the whole layout as the server now holds it. It says so when it
 *  fails: a layout that didn't save must not look saved. */
export async function patchLayout(patch: LayoutPatch, who?: string | null): Promise<Layout> {
  const r = await api.patch<{ value?: unknown }>(`/prefs/${encodeURIComponent(PREF_KEY)}`, patch);
  const l = r && r.value !== undefined ? cleanLayout(r.value) : await loadLayout(who);
  keep(l, who);
  return l;
}
/** What Customize changed (blocks, order, where Home opens), and nothing it didn't: null when nothing changed. */
export function customizedPatch(before: Layout, after: Layout): LayoutPatch | null {
  const out: LayoutPatch = {}, same = (a: unknown, b: unknown) => JSON.stringify(a ?? null) === JSON.stringify(b ?? null), list = (v?: string[]) => (v && v.length ? v : null);
  // An emptied list goes as an empty list: the same thing to the server as "the default", and one it takes.
  for (const k of ["hidden", "shown", "order"] as const) if (!same(list(before[k]), list(after[k]))) out[k] = after[k] ?? [];
  if (!same(before.tab, after.tab)) out.tab = after.tab ?? null;
  if (!same(before.period, after.period)) out.period = after.period ?? null;
  return Object.keys(out).length ? out : null;
}
/** The change a snooze makes. */
export const snoozePatch = (it: Pick<FeedItem, "key" | "count">, how: SnoozeHow, now = new Date()): LayoutPatch =>
  ({ snooze: { [it.key]: how === "never" ? { never: true } : { until: how === "tomorrow" ? "tomorrow" : snoozeUntil("week", now), count: it.count } } });

export function isShown(l: Layout, id: string): boolean {
  const b = BLOCKS.find((x) => x.id === id);
  if (!b) return false;
  if (b.always) return true;
  return b.extra ? !!l.shown?.includes(id) : !l.hidden?.includes(id);
}
/** The blocks of one tab in this person's order (unknown to the saved order: at the end, as built). */
export function ordered(l: Layout, tab: BlockDef["tab"]): BlockDef[] {
  const mine = BLOCKS.filter((b) => b.tab === tab);
  const at = (id: string) => { const i = l.order?.indexOf(id) ?? -1; return i < 0 ? 1000 + mine.findIndex((b) => b.id === id) : i; };
  return [...mine].sort((a, b) => at(a.id) - at(b.id));
}
export function setShown(l: Layout, id: string, on: boolean): Layout {
  const b = BLOCKS.find((x) => x.id === id);
  if (!b || b.always) return l;
  const without = (a: string[] | undefined) => (a || []).filter((x) => x !== id);
  return b.extra ? { ...l, shown: on ? [...without(l.shown), id] : without(l.shown) } : { ...l, hidden: on ? without(l.hidden) : [...without(l.hidden), id] };
}
/** Move a block one place up or down within its tab, or onto another block's place (drag). */
export function moveBlock(l: Layout, id: string, to: number | string): Layout {
  const b = BLOCKS.find((x) => x.id === id);
  if (!b) return l;
  const ids = ordered(l, b.tab).map((x) => x.id), from = ids.indexOf(id);
  const target = typeof to === "number" ? from + to : ids.indexOf(to);
  if (from < 0 || target < 0 || target >= ids.length || target === from) return l;
  ids.splice(target, 0, ...ids.splice(from, 1));
  const others = BLOCKS.filter((x) => x.tab !== b.tab).flatMap((x) => (l.order?.includes(x.id) ? [x.id] : []));
  return { ...l, order: [...others, ...ids] };
}

/* Needs you: snooze. A snoozed row comes back by itself when its count grows. */
export function isSnoozed(l: Layout, it: Pick<FeedItem, "key" | "count">, now = Date.now()): boolean {
  const s = l.snooze?.[it.key];
  if (!s) return false;
  if ("never" in s) return true;
  return Date.parse(s.until) > now && it.count <= s.count;
}
/** "Until tomorrow" ends at 06:00 on the shop's clock, wherever this browser is. */
export function snoozeUntil(how: "tomorrow" | "week", now = new Date(), tz?: string | null): string {
  if (how === "week") return new Date(now.getTime() + 7 * 86400000).toISOString();
  if (tz) {
    const [y, m, d] = shopToday(tz, now).split("-").map(Number);
    const next = new Date(Date.UTC(y, m - 1, d + 1)).toISOString().slice(0, 10);
    const at = fromShopWall(`${next}T06:00:00`, tz);
    if (at) return new Date(at).toISOString();
  }
  const until = new Date(now); until.setDate(until.getDate() + 1); until.setHours(6, 0, 0, 0);
  return until.toISOString();
}
export type SnoozeHow = "tomorrow" | "week" | "never";
export function snoozeItem(l: Layout, it: Pick<FeedItem, "key" | "count">, how: SnoozeHow, now = new Date(), tz?: string | null): Layout {
  return { ...l, snooze: { ...l.snooze, [it.key]: how === "never" ? { never: true } : { until: snoozeUntil(how, now, tz), count: it.count } } };
}
export function unsnooze(l: Layout, key: string): Layout {
  const { [key]: _gone, ...rest } = l.snooze || {};
  return { ...l, snooze: Object.keys(rest).length ? rest : undefined };
}
