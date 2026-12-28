import { useState } from "react";
import type React from "react";
import FloatingMenu from "./FloatingMenu";
import { M } from "./Shell";

/** Where a right-click on a selected row happened, or null while the menu is closed. */
export function useSelectionMenu() {
  const [at, setAt] = useState<{ x: number; y: number } | null>(null);
  return { at, openAt: (e: React.MouseEvent) => { e.preventDefault(); setAt({ x: e.clientX, y: e.clientY }); }, close: () => setAt(null) };
}

type Item = { label: string; icon: string; onClick: () => void; danger?: boolean };
const row = "w-full flex items-center gap-2 px-2 py-1.5 rounded-lg hover:bg-slate-50 focus:bg-slate-50 outline-none text-left text-xs font-medium";

/** The bulk actions at the pointer. A shortcut only: the same actions stay as buttons in the heading row,
    for keyboard and touch. Pass only what the person may do. */
export default function SelectionMenu({ menu, count, items, onClear }: { menu: ReturnType<typeof useSelectionMenu>; count: number; items: Item[]; onClear: () => void }) {
  if (!menu.at || !count) return null;
  const { x, y } = menu.at;
  return (
    <>
      <span data-selection-menu aria-hidden="true" className="fixed w-px h-px" style={{ left: x, top: y }} />
      <FloatingMenu key={`${x}-${y}`} anchorSel="[data-selection-menu]" onClose={menu.close} width={208}>
        <div className="px-2 py-1 text-xs font-semibold text-ink-tertiary">{count} selected</div>
        {items.map((i) => (
          <button key={i.label} type="button" onClick={() => { menu.close(); i.onClick(); }} className={`${row} ${i.danger ? "text-rose-600" : "text-ink-primary"}`}>
            <M n={i.icon} c={`text-sm ${i.danger ? "" : "text-ink-tertiary"}`} />{i.label}
          </button>
        ))}
        <div className="border-t border-slate-100 my-1" />
        <button type="button" onClick={() => { menu.close(); onClear(); }} className={`${row} text-ink-primary`}><M n="close" c="text-sm text-ink-tertiary" />Clear selection</button>
      </FloatingMenu>
    </>
  );
}
