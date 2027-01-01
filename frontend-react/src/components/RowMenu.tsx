import { useEffect, useState } from "react";
import { createPortal } from "react-dom";
import { M } from "./Shell";

export type RowMenuItem = { label: string; icon: string; onClick: () => void; danger?: boolean };
/* The "⋮" at the end of a row. The row itself opens the record; this holds the extra actions.
   The menu is fixed to the viewport so a scrolling table never clips it. */
export function RowMenu({ items, label = "More actions" }: { items: RowMenuItem[]; label?: string }) {
  const [at, setAt] = useState<{ top?: number; bottom?: number; right: number } | null>(null);
  useEffect(() => {
    if (!at) return;
    const k = (e: KeyboardEvent) => { if (e.key === "Escape") setAt(null); };
    const close = () => setAt(null);
    window.addEventListener("keydown", k); window.addEventListener("resize", close);
    return () => { window.removeEventListener("keydown", k); window.removeEventListener("resize", close); };
  }, [at]);
  return (
    <span onClick={(e) => e.stopPropagation()} className="inline-flex">
      <button type="button" aria-label={label} title={label} aria-haspopup="menu" aria-expanded={!!at}
        onClick={(e) => {
          if (at) { setAt(null); return; }
          const r = e.currentTarget.getBoundingClientRect();
          const right = Math.max(8, window.innerWidth - r.right);
          setAt(r.bottom + 48 * items.length + 24 > window.innerHeight ? { bottom: window.innerHeight - r.top + 4, right } : { top: r.bottom + 4, right });
        }}
        className={`hit44 w-8 h-8 -my-1.5 inline-grid place-items-center rounded-md text-ink-tertiary hover:text-ink-primary hover:bg-slate-100 ${at ? "bg-slate-100 text-ink-primary" : ""}`}>
        <M n="more_vert" c="text-base" />
      </button>
      {at && createPortal(
        <div onClick={(e) => e.stopPropagation()}>
          <div className="fixed inset-0 z-40" aria-hidden="true" onClick={() => setAt(null)} />
          <div role="menu" style={{ top: at.top, bottom: at.bottom, right: at.right }} className="fixed z-50 w-48 rounded-lg bg-white p-1.5 text-left shadow-clay-drawer ring-1 ring-[rgb(var(--c-hairline))]">
            {items.map((it) => (
              <button key={it.label} role="menuitem" type="button" onClick={() => { setAt(null); it.onClick(); }}
                className={`w-full flex items-center gap-2.5 px-2.5 py-2 max-sm:min-h-11 rounded-md text-sm hover:bg-slate-50 ${it.danger ? "text-rose-600" : "text-ink-primary"}`}>
                <M n={it.icon} c={`text-base ${it.danger ? "" : "text-ink-tertiary"}`} />{it.label}
              </button>
            ))}
          </div>
        </div>, document.body)}
    </span>
  );
}
