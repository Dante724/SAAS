import { useEffect, useRef, type ReactNode } from "react";
import { IconButton } from "./Button";
import { X } from "lucide-react";

// The app's one pop-up: the same backdrop as the Drawer, one white card, one header (title, close),
// a body, and a footer whose main button comes first, on the left. Three widths:
// sm 400 (a question or one field), md 520 (default: a short form), lg 720 (a table or preview).
// `form` (440) is the open job's window: 24px sides, its text under the title, no line above the
// buttons, and on a phone it sits at the bottom of the screen.
// Escape closes only the top-most panel or pop-up.
const WIDTH = { sm: 400, form: 440, md: 520, lg: 720 } as const;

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
      if (!closeDisabled) onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose, closeDisabled]);
  const form = size === "form";
  return (
    <div ref={root} className={`fixed inset-0 flex justify-center ${form ? "items-center p-4 max-sm:items-end max-sm:p-0" : "items-center p-4"}`} style={{ zIndex: z }}
      role={role} aria-modal="true" aria-label={label ?? (typeof title === "string" ? title : undefined)}>
      <div className="absolute inset-0 bg-ink-primary/40" aria-hidden="true" onClick={() => { if (!closeDisabled) onClose(); }} />
      <div className={`relative w-full max-h-[90vh] bg-white shadow-menu flex flex-col ${form ? "form-sheet rounded-lg max-sm:rounded-b-none max-sm:!max-w-none" : "rounded-2xl border border-slate-200"}`} style={{ maxWidth: WIDTH[size] }}>
        <div className={`flex items-start justify-between gap-3 ${form ? "px-6 pt-5 max-sm:px-4" : "px-5 pt-4 pb-3"}`}>
          <div className="min-w-0">
            <h2 className="text-base font-semibold text-ink-primary">{title}</h2>
            {sub && <div className={form ? "mt-1 text-label text-ink-secondary" : "text-xs text-ink-tertiary mt-0.5"}>{sub}</div>}
          </div>
          <IconButton label="Close" onClick={onClose} disabled={closeDisabled} className="disabled:opacity-30" icon={<X size={18} aria-hidden />} />
        </div>
        {children != null && <div className={`flex-1 overflow-y-auto text-sm text-ink-secondary ${form ? "space-y-4 px-6 pb-1 pt-5 max-sm:px-4" : "space-y-3 px-5 pb-4"}`}>{children}</div>}
        {footer && <div className={`flex flex-wrap items-center ${form ? "gap-2.5 px-6 pb-6 pt-5 max-sm:px-4" : "gap-2 border-t border-slate-200 px-5 py-4"}`}>{footer}</div>}
      </div>
    </div>
  );
}
