import { useEffect, useRef, type ReactNode } from "react";
import { IconButton } from "./Button";
import { X } from "lucide-react";

// The app's one pop-up: the same backdrop as the Drawer, one white card, one header (title, close),
// a body, and a footer whose main button comes first, on the left. Three widths:
// sm 400 (a question or one field), md 520 (default: a short form), lg 720 (a table or preview).
// Escape closes only the top-most panel or pop-up.
const WIDTH = { sm: 400, md: 520, lg: 720 } as const;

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
  return (
    <div ref={root} className="fixed inset-0 flex items-center justify-center p-4" style={{ zIndex: z }}
      role={role} aria-modal="true" aria-label={label ?? (typeof title === "string" ? title : undefined)}>
      <div className="absolute inset-0 bg-ink-primary/40" aria-hidden="true" onClick={() => { if (!closeDisabled) onClose(); }} />
      <div className="relative w-full max-h-[90vh] bg-white rounded-2xl border border-slate-200 shadow-menu flex flex-col" style={{ maxWidth: WIDTH[size] }}>
        <div className="flex items-start justify-between gap-3 px-5 pt-4 pb-3">
          <div className="min-w-0">
            <h2 className="text-base font-semibold text-ink-primary">{title}</h2>
            {sub && <div className="text-xs text-ink-tertiary mt-0.5">{sub}</div>}
          </div>
          <IconButton label="Close" onClick={onClose} disabled={closeDisabled} className="disabled:opacity-30" icon={<X size={18} aria-hidden />} />
        </div>
        {children != null && <div className="flex-1 overflow-y-auto px-5 pb-4 space-y-3 text-sm text-ink-secondary">{children}</div>}
        {footer && <div className="px-5 py-4 border-t border-slate-200 flex flex-wrap items-center gap-2">{footer}</div>}
      </div>
    </div>
  );
}
