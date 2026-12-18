// "You have unsaved changes": one guard for a screen with edits that haven't been saved.
// A screen calls useUnsavedChanges(dirty). While anything is dirty:
//  - closing or reloading the tab gets the browser's own "leave site?" prompt (beforeunload);
//  - clicking an in-app link (the sidebar, a breadcrumb) asks first, in the app's dialog;
//  - code that switches views without a link (Settings' own section list) awaits confirmLeave().
// The app uses <BrowserRouter> (no data router, so no useBlocker): links are caught at the document.
import { useEffect, useId } from "react";
import { confirmDialog } from "./dialog";

export const LEAVE_MESSAGE = "You have unsaved changes. Leave without saving?";

const dirty = new Set<string>();
let asking: Promise<boolean> | null = null;

export const hasUnsavedChanges = () => dirty.size > 0;

function onBeforeUnload(e: BeforeUnloadEvent) {
  if (!dirty.size) return;
  e.preventDefault();
  e.returnValue = "";
}

function onLinkClick(e: MouseEvent) {
  if (!dirty.size || e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
  const a = (e.target as Element | null)?.closest?.("a[href]") as HTMLAnchorElement | null;
  if (!a || (a.target && a.target !== "_self") || a.hasAttribute("download")) return;
  const to = new URL(a.href, window.location.href);
  if (to.origin !== window.location.origin) return;               // another site: beforeunload asks
  if (to.pathname === window.location.pathname && to.search === window.location.search) return;   // same page
  e.preventDefault();
  e.stopPropagation();                                             // the router's own handler waits
  void confirmLeave().then((ok) => { if (ok) a.click(); });       // nothing dirty now, so it goes through
}

function listen(on: boolean) {
  if (on) {
    window.addEventListener("beforeunload", onBeforeUnload);
    document.addEventListener("click", onLinkClick, true);
  } else {
    window.removeEventListener("beforeunload", onBeforeUnload);
    document.removeEventListener("click", onLinkClick, true);
  }
}

function mark(id: string, on: boolean) {
  if (on) dirty.add(id); else dirty.delete(id);
  listen(dirty.size > 0);
}

/** True when it's fine to leave: nothing unsaved, or the user chose Leave (the edits are dropped). */
export function confirmLeave(): Promise<boolean> {
  if (!dirty.size) return Promise.resolve(true);
  if (!asking) {
    asking = confirmDialog(LEAVE_MESSAGE, { confirmLabel: "Leave", cancelLabel: "Stay", safeFirst: true }).then((ok) => {
      asking = null;
      if (ok) { dirty.clear(); listen(false); }
      return ok;
    });
  }
  return asking;
}

/** Warn before leaving while `isDirty` (tab close, in-app links, confirmLeave). */
export function useUnsavedChanges(isDirty: boolean) {
  const id = useId();
  useEffect(() => {
    mark(id, isDirty);
    return () => mark(id, false);
  }, [id, isDirty]);
}
