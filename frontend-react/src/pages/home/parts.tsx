import { useEffect, useState, type ReactNode } from "react";
import { Link } from "react-router-dom";
import { useMe } from "../../context/Me";
import { mayOpen } from "./links";

/** The white card every Home block sits on: 8px corners, a hairline, no shadow to speak of. */
export function Card({ children, className = "", label }: { children: ReactNode; className?: string; label?: string }) {
  return <section aria-label={label} className={`min-w-0 rounded-lg bg-white shadow-control ${className}`}>{children}</section>;
}

/** A block that didn't load says so and offers to try again. It never shows a zero or an all-clear. */
export function BlockFailed({ what, onRetry, className = "" }: { what: string; onRetry: () => void; className?: string }) {
  return (
    <div role="alert" className={`flex flex-col items-center justify-center gap-1 px-4 py-6 text-center text-sm text-ink-secondary ${className}`}>
      <p className="font-medium text-ink-primary">{what} didn't load</p>
      <p className="text-label text-ink-tertiary">Everything else on this page is up to date.</p>
      <button type="button" onClick={onRetry} className="hit44 mt-2 inline-flex h-[34px] items-center rounded-md bg-white px-3 text-sm font-medium text-ink-primary shadow-control hover:bg-slate-50 max-sm:h-11">Try again</button>
    </div>
  );
}

/** A number that opens the list or report behind it. Without the right to open it, it is plain text. */
export function NumLink({ to, children, className = "", label, title }: { to?: string | null; children: ReactNode; className?: string; label?: string; title?: string }) {
  const { me, can } = useMe();
  if (!to || !mayOpen(me, can, to)) return <span className={className} title={title}>{children}</span>;
  return <Link to={to} aria-label={label} title={title} className={`rounded-sm outline-none hover:text-primary focus-visible:ring-2 focus-visible:ring-primary/40 ${className}`}>{children}</Link>;
}
/** A quiet text link under a card ("Open overdue invoices"), left out when the target can't be opened. */
export function OpenLink({ to, children }: { to?: string | null; children: ReactNode }) {
  const { me, can } = useMe();
  if (!to || !mayOpen(me, can, to)) return null;
  return <Link to={to} className="hit44 text-label font-medium text-primary hover:underline">{children}</Link>;
}
/** True on a phone-sized window (the same line as Tailwind's max-sm). */
export function usePhone(): boolean {
  const q = "(max-width: 639px)", get = () => typeof window !== "undefined" && !!window.matchMedia && window.matchMedia(q).matches;
  const [phone, setPhone] = useState(get);
  useEffect(() => {
    if (typeof window === "undefined" || !window.matchMedia) return;
    const m = window.matchMedia(q), on = () => setPhone(m.matches);
    m.addEventListener?.("change", on);
    return () => m.removeEventListener?.("change", on);
  }, []);
  return phone;
}
export const Sk = ({ className = "" }: { className?: string }) => <span aria-hidden className={`sk block ${className}`} />;
