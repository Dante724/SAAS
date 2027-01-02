import { useEffect, useRef, useState, type KeyboardEvent as ReactKeyboardEvent, type ReactNode } from "react";
import { IconButton } from "./Button";
import { X } from "lucide-react";

// The app's one side panel: one backdrop, one header (title, line under it, close), a body that
// scrolls, and a footer whose main button comes first, on the left. Three widths:
// sm 440 (a short form), md 560 (default), lg 840 (a record with tabs). Escape closes it.
// A record with its own header (status, timer, menu) passes `header`; `flush` drops the body's
// padding for screens that lay out their own sections (tables, tab panels).
// `form` (740) is the create form: hairlines, 28px sides, and room for an `aside` beside it.
const WIDTH = { sm: 440, md: 560, form: 740, lg: 840 } as const;

export default function Drawer({ title, sub, label, onClose, children, footer, tabs, header, flush, size = "md", z = 50, aside }: {
  title?: ReactNode;
  sub?: ReactNode;
  label: string;          // accessible name, e.g. "Edit client"
  onClose: () => void;
  children: ReactNode;
  footer?: ReactNode;     // main button first
  tabs?: ReactNode;       // optional <Tabs> row under the header, outside the scrolling body
  header?: ReactNode;     // replaces the title row (the record brings its own close button)
  flush?: boolean;        // body without padding
  size?: keyof typeof WIDTH;
  aside?: ReactNode;      // a panel to the right of the whole drawer, header to footer
  z?: number;             // lets a drawer open on top of another
}) {
  const root = useRef<HTMLDivElement>(null);
  // Closing puts the keyboard back on the button that opened the panel, unless focus already went elsewhere.
  const [opener] = useState(() => document.activeElement as HTMLElement | null);
  useEffect(() => () => {
    if (opener?.isConnected && (!document.activeElement || document.activeElement === document.body)) opener.focus({ preventScroll: true });
  }, [opener]);
  // Opening moves the keyboard into the panel. A panel whose own field already took it (autoFocus)
  // keeps it there; otherwise the panel itself holds it, so the next Tab lands on its first control
  // and a screen reader says its name. Nothing is typed into and no phone keyboard opens.
  const panel = useRef<HTMLDivElement>(null);
  // A panel or dialog opened on top of this one (a new client from a job) keeps the keyboard it took.
  useEffect(() => {
    const at = document.activeElement, open = document.querySelectorAll('[aria-modal="true"]');
    if (!root.current || root.current.contains(at) || open[open.length - 1] !== root.current || at?.closest('[aria-modal="true"]')) return;
    panel.current?.focus({ preventScroll: true });
  }, []);
  // Tab goes round inside the panel instead of out to the page behind it.
  const round = (e: ReactKeyboardEvent) => {
    if (e.key !== "Tab" || e.defaultPrevented || !root.current?.contains(e.target as Node)) return;
    const all = [...root.current.querySelectorAll<HTMLElement>('a[href],button,input,select,textarea,[tabindex]')]
      .filter((el) => el.tabIndex >= 0 && !el.hasAttribute("disabled") && el.getClientRects().length > 0);
    const [from, to] = e.shiftKey ? [all[0], all[all.length - 1]] : [all[all.length - 1], all[0]];
    if (to && (document.activeElement === from || (e.shiftKey && document.activeElement === panel.current))) { e.preventDefault(); to.focus(); }
  };
  useEffect(() => {
    // Only the top-most panel or dialog closes, so Escape in a drawer opened from another drawer
    // (a client from a job) closes just that one.
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      const open = document.querySelectorAll('[aria-modal="true"]');
      if (open.length && open[open.length - 1] !== root.current) return;
      e.stopImmediatePropagation();     // one press closes one: what is under it must not see itself on top now
      onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);
  const form = size === "form";
  return (
    <div ref={root} onKeyDown={round} className="fixed inset-0 flex justify-end" style={{ zIndex: z }} role="dialog" aria-modal="true" aria-label={label}>
      <div className="absolute inset-0 bg-ink-primary/40" aria-hidden="true" onClick={onClose} />
      <div ref={panel} tabIndex={-1} className="relative flex h-full max-w-full bg-white shadow-clay-drawer animate-drawer-in outline-none">
      <div className="flex h-full min-w-0 max-w-full flex-col" style={{ width: WIDTH[size] }}>
        {header ?? (
          <div className={form ? "flex items-start justify-between gap-3 px-7 pb-4 pt-5 max-sm:px-4" : `flex items-start justify-between gap-3 px-5 py-4 ${tabs ? "pb-1" : "border-b border-slate-200"}`}>
            <div className="min-w-0">
              <h2 className={form ? "truncate text-[22px] font-semibold leading-8 tracking-tight text-ink-primary" : "text-title font-semibold text-ink-primary truncate"}>{title}</h2>
              {sub && <div className={`mt-0.5 text-ink-tertiary ${form ? "text-label" : "text-xs"}`}>{sub}</div>}
            </div>
            <IconButton label="Close" onClick={onClose} className={form ? "max-sm:-my-1 max-sm:h-11 max-sm:w-11" : ""} icon={<X size={18} aria-hidden />} />
          </div>
        )}
        {tabs && <div className={`flex-shrink-0 ${form ? "px-7 pb-5 max-sm:px-4" : "px-5"}`}>{tabs}</div>}
        <div className={`flex-1 overflow-y-auto ${flush ? "" : form ? "px-7 pb-6 pt-1 max-sm:px-4" : "p-5 space-y-4"}`}>{children}</div>
        {/* A soft edge above the footer, so content scrolling underneath reads as "more below". */}
        {footer && <div className={`drawer-foot relative flex flex-wrap items-center border-t bg-white ${form ? "gap-2.5 border-hairline px-7 py-3.5 max-sm:px-4" : "gap-2 border-slate-200 px-5 py-4 shadow-[0_-6px_12px_-8px_rgb(15_23_42/0.12)]"}`}>{footer}</div>}
      </div>
      {aside}
      </div>
    </div>
  );
}
