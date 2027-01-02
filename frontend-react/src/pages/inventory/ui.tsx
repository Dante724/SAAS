// The pieces every Inventory drawer shares: a message, a small table, and names for warehouses.
import type { ReactNode } from "react";
import Drawer from "../../components/Drawer";
import { getLocationScope, idempotencyKey } from "../../api/client";
import { fmtDay } from "../../lib/serverTime";
import { fmtAt, knownShopTz, toShopWall } from "../../lib/shopTime";

/** The reply to an earlier try was lost and the form has changed since: nobody can tell from here whether it was saved. */
export const MAYBE_SAVED = "This may already be saved. Check the list, and save again only if it isn't there.";
export const maybeSaved = (e: any): boolean => e?.status === 422 && /Idempotency-Key/i.test(e?.message || "");
/** The words for a save that failed. `key` is the form's once-only key: after MAYBE_SAVED it is a new one, so the person who checked can save. */
export function saveError(e: any, key: { current: string }, otherwise: string): string {
  if (!maybeSaved(e)) return e?.message || otherwise;
  key.current = idempotencyKey();
  return MAYBE_SAVED;
}

/** Beside MAYBE_SAVED: the list it would be in, opened beside this page so nothing typed is lost. */
export function OpenList({ tab, word }: { tab: string; word: string }) {
  return <a href={`/inventory?tab=${tab}`} target="_blank" rel="noopener" className="hit44 whitespace-nowrap font-medium underline">Open {word}</a>;
}

/** What went wrong, or what just happened, at the top of a drawer. `list`: where a document that may already be saved would be. */
export function Said({ err, done, list }: { err?: string | null; done?: string | null; list?: { tab: string; word: string } }) {
  if (err) return <p role="alert" className="mb-4 rounded-md bg-rose-50 px-3 py-2 text-sm text-rose-700">{err}
    {list && err === MAYBE_SAVED && <> <OpenList {...list} /></>}</p>;
  if (done) return <p role="status" className="mb-4 rounded-md bg-emerald-50 px-3 py-2 text-sm text-emerald-800">{done}</p>;
  return null;
}

export type Missed = { id: number; code: string; why: string };
/** Scans that didn't go through: one entry each, until it is tried again or cleared by hand, so a unit is never lost quietly. */
export function MissedScans({ list, what, onRetry, onClear, busy }: {
  list: Missed[]; /** "wasn't counted" */ what: string; onRetry: (id: number) => void; onClear: (id: number) => void; busy?: boolean;
}) {
  if (!list.length) return null;
  return (
    <ul role="alert" className="space-y-1 rounded-md bg-rose-50 px-3 py-2 text-sm text-rose-700">
      {list.map((x) => (
        <li key={x.id} className="flex flex-wrap items-baseline gap-x-4 gap-y-1">
          <span className="min-w-0 flex-1 basis-48"><span className="font-medium">{x.code} {what}.</span> {x.why}</span>
          <span className="flex gap-4">
            <button type="button" disabled={busy} aria-label={`Try ${x.code} again`} onClick={() => onRetry(x.id)} className="hit44 font-medium underline disabled:opacity-50">Try again</button>
            <button type="button" aria-label={`Clear ${x.code}`} onClick={() => onClear(x.id)} className="hit44 font-medium underline">Clear</button>
          </span>
        </li>))}
    </ul>
  );
}

/** A table inside a drawer: thin lines on the drawer's own white, no box around it. */
export function Lines({ children, min = "", stack }: { children: ReactNode; /** e.g. "sm:min-w-[620px]" */ min?: string; /** Each row becomes a small form on a phone. */ stack?: boolean }) {
  return <div className="sheet-table sheet-tight -mx-4 overflow-x-auto max-sm:mx-0"><table className={`w-full border-collapse text-left ${stack ? "stack-lines max-sm:[&_td]:!p-0 max-sm:[&_td]:!h-auto max-sm:[&_tr]:!px-0.5" : ""} ${min}`}>{children}</table></div>;
}

/** A line of facts under the title. */
export function Facts({ children }: { children: ReactNode }) {
  return <div className="mb-6 grid grid-cols-3 gap-5 max-sm:grid-cols-2 max-sm:gap-4">{children}</div>;
}

export type WarehouseOpt = { id: string; name: string; location_id?: string | null; is_default?: boolean };
/** What to call a warehouse. Every location's own one is named "Main stock", so the location says which
 *  it is; the warehouse's own name follows only where a location has more than one. */
export function warehouseName(w: WarehouseOpt, all: WarehouseOpt[], placeOf: (id?: string) => string | undefined): string {
  const place = placeOf(w.location_id || undefined);
  if (!place) return w.name;
  return all.filter((x) => x.location_id === w.location_id).length > 1 ? `${place}, ${w.name}` : place;
}

/** The create form's drawer (740px, hairlines, 34px fields), for every Inventory form and record. */
export function SheetDrawer({ children, ...props }: Parameters<typeof Drawer>[0]) {
  return <Drawer size="form" {...props}><div className="form-sheet space-y-5">{children}</div></Drawer>;
}

/** Where a form starts: the location picked in the header, else the person's own, else the first. */
export function homePlace(list: { id: string }[], own?: string | null): string {
  return [getLocationScope(), own].find((id) => id && list.some((l) => l.id === id)) || list[0]?.id || "";
}

/** The day something happened, as the shop's calendar has it, in the form the whole app uses. A bare date
 *  stays the day it says. The component that shows it calls useShopTz(), so it draws again once the zone is known. */
export function shopDay(iso?: string | null): string {
  const tz = knownShopTz();
  return fmtDay(tz && iso && iso.length > 10 ? toShopWall(iso, tz)?.slice(0, 10) : iso);
}
/** The moment something happened, on the shop's clock. */
export const shopTime = (iso?: string | null): string => fmtAt(iso, knownShopTz());

/** A document's number in a list: blue, and it opens the document. */
export function NumberLink({ onClick, children }: { onClick: () => void; children: ReactNode }) {
  return <button type="button" onClick={(e) => { e.stopPropagation(); onClick(); }} className="whitespace-nowrap font-medium tabular-nums text-primary hover:underline">{children}</button>;
}
