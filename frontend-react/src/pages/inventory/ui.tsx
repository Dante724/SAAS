// The pieces every Inventory drawer shares: a message, a small table, and names for warehouses.
import type { ReactNode } from "react";
import Drawer from "../../components/Drawer";
import { getLocationScope } from "../../api/client";

/** What went wrong, or what just happened, at the top of a drawer. */
export function Said({ err, done }: { err?: string | null; done?: string | null }) {
  if (err) return <p role="alert" className="mb-4 rounded-md bg-rose-50 px-3 py-2 text-sm text-rose-700">{err}</p>;
  if (done) return <p role="status" className="mb-4 rounded-md bg-emerald-50 px-3 py-2 text-sm text-emerald-800">{done}</p>;
  return null;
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
