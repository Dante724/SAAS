import { useEffect, useRef, type ReactNode } from "react";
import { IconButton } from "./Button";
import { X } from "lucide-react";

// The app's one pop-up: the same backdrop as the Drawer, one white card, one header (title, close),
// a body, and a footer whose main button comes first, on the left. Three widths:
// sm 400 (a question or one field), md 520 (default: a short form), lg 720 (a table or preview).
// `form` (440) is the open job's window: 24px sides, its text under the title, no line above the
// buttons, and on a phone it sits at the bottom of the screen.
// Escape closes only the top-most panel or pop-up.
// `sheet` (808) is the same window, wide, with a 22px title: a page of things to look over.
const WIDTH = { sm: 400, form: 440, md: 520, lg: 720, sheet: 808 } as const;

export default function Dialog({ title, sub, label, onClose, children, footer, size = "md", z = 60, role = "dialog", closeDisabled }: {
  title: ReactNode;
  sub?: ReactNode;
  label?: string;          // accessible name when the title isn't plain text
  onClose: () => void;
  children?: ReactNode;
  footer?: ReactNode;      // main button first
  size?: keyof typeof WIDTH;
  z?: number;              // above a drawer by default
  role?: "dialog" | "alertdialog";
  closeDisabled?: boolean; // e.g. while a card charge is running: no X, Escape or backdrop close
}) {
  const root = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      const open = document.querySelectorAll('[aria-modal="true"]');
      if (open.length && open[open.length - 1] !== root.current) return;
      e.stopImmediatePropagation();     // one press closes one: what is under it must not see itself on top now
      if (!closeDisabled) onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose, closeDisabled]);
  const wide = size === "sheet", form = size === "form" || wide;
  return (
    <div ref={root} className={`fixed inset-0 flex justify-center ${form ? "items-center p-4 max-sm:items-end max-sm:p-0" : "items-center p-4"}`} style={{ zIndex: z }}
      role={role} aria-modal="true" aria-label={label ?? (typeof title === "string" ? title : undefined)}>
      {/* The second click of a double click on the button that opened this lands here: it is not an answer. */}
      <div className="absolute inset-0 bg-ink-primary/40" aria-hidden="true" onClick={(e) => { if (e.detail > 1) return; if (!closeDisabled) onClose(); }} />
      <div className={`relative w-full max-h-[90vh] bg-white shadow-menu flex flex-col ${form ? "form-sheet rounded-lg max-sm:rounded-b-none max-sm:!max-w-none" : "rounded-2xl border border-slate-200"}`} style={{ maxWidth: WIDTH[size] }}>
        <div className={`flex items-start justify-between gap-3 ${wide ? "px-7 pt-5 max-sm:px-4" : form ? "px-6 pt-5 max-sm:px-4" : "px-5 pt-4 pb-3"}`}>
          <div className="min-w-0">
            <h2 className={`font-semibold text-ink-primary ${wide ? "text-[22px] leading-8 tracking-tight max-sm:text-xl" : "text-base"}`}>{title}</h2>
            {sub && <div className={form ? "mt-1 text-label text-ink-secondary" : "text-xs text-ink-tertiary mt-0.5"}>{sub}</div>}
          </div>
          <IconButton label="Close" onClick={onClose} disabled={closeDisabled} className="disabled:opacity-30" icon={<X size={18} aria-hidden />} />
        </div>
        {children != null && <div className={`flex-1 overflow-y-auto text-sm text-ink-secondary ${wide ? "space-y-4 px-7 pb-5 pt-4 max-sm:px-4" : form ? "space-y-4 px-6 pb-1 pt-5 max-sm:px-4" : "space-y-3 px-5 pb-4"}`}>{children}</div>}
        {footer && <div className={`flex flex-wrap items-center ${wide ? "gap-2.5 border-t border-hairline px-7 py-3.5 max-sm:px-4" : form ? "gap-2.5 px-6 pb-6 pt-5 max-sm:px-4" : "gap-2 border-t border-slate-200 px-5 py-4"}`}>{footer}</div>}
      </div>
    </div>
  );
}
