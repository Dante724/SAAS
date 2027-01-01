// A list page in the work order's look: one row of controls, then a white sheet.
import type { ReactNode } from "react";
import { M } from "./Shell";

/** Buttons on the left (the main one first), what narrows the list on the right. */
export function Toolbar({ children, right, label }: { children?: ReactNode; right?: ReactNode; label?: string }) {
  return (
    <div className="form-sheet flex flex-wrap items-center gap-2.5" role={label ? "group" : undefined} aria-label={label}>
      {children}
      {right && <div className="ml-auto flex flex-wrap items-center gap-2.5 max-sm:ml-0 max-sm:w-full">{right}</div>}
    </div>
  );
}

export function SearchBox({ value, onChange, label, placeholder }: { value: string; onChange: (v: string) => void; label: string; placeholder: string }) {
  return (
    <div className="relative w-64 max-sm:w-full">
      <M n="search" c="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-base text-ink-tertiary" />
      <input type="search" value={value} onChange={(e) => onChange(e.target.value)} aria-label={label} placeholder={placeholder} className="glass-input w-full !pl-9" />
    </div>
  );
}

/** The white sheet a table sits on. `tight`: 48px rows, for lists with one line in a row. */
export function TableSheet({ children, footer, tight = true, className = "" }: { children: ReactNode; footer?: ReactNode; tight?: boolean; className?: string }) {
  return (
    <div className={`sheet-table ${tight ? "sheet-tight" : ""} overflow-hidden rounded-lg bg-white shadow-control ${className}`}>
      <div className="overflow-x-auto">{children}</div>
      {footer}
    </div>
  );
}

export const TABLE = "w-full border-collapse text-left";
export const HEAD = "border-b text-ink-tertiary";
export const BODY = "divide-y divide-[rgb(var(--c-hairline))] text-ink-secondary";

/** A list that didn't load says so, and offers to try again: never "nothing here". */
export function RowsFailed({ cols, what, onRetry }: { cols: number; what: string; onRetry: () => void }) {
  return <tr><td colSpan={cols}><LoadFailed what={what} onRetry={onRetry} /></td></tr>;
}
export function LoadFailed({ what, onRetry, className = "" }: { what: string; onRetry: () => void; className?: string }) {
  return (
    <p role="alert" className={`text-sm text-rose-600 ${className}`}>
      Couldn't load {what}. <button type="button" onClick={onRetry} className="hit44 font-medium text-primary hover:underline">Try again</button>
    </p>
  );
}
