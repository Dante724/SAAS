import type { ReactNode } from "react";
import TeklySelect from "../../components/TeklySelect";
import { M } from "../../components/Shell";

// The parts an open job is laid out with: the facts under its number, values with a small label,
// sections split by one thin line, and one-line rows. Sizes are the work order's: 16 for a section,
// 14 for a value or button, 13 for a label.

export const LABEL = "mb-1.5 block text-label font-medium text-ink-secondary";
export const INPUT = "glass-input block w-full text-ink-primary";
/** A small coloured tag beside the job's number: 24px high, 4px corners. */
export const TAG = "inline-flex h-6 items-center gap-1 whitespace-nowrap rounded px-2 text-label font-medium";

/** One fact in the line under the header. */
export function Fact({ label, first, children }: { label: ReactNode; first?: boolean; children: ReactNode }) {
  return (
    <div className={`min-w-0 ${first ? "" : "sm:border-l sm:border-hairline sm:pl-5"}`}>
      <div className="text-label text-ink-tertiary">{label}</div>
      <div className="mt-1 flex h-6 min-w-0 items-center gap-1.5 whitespace-nowrap text-sm font-medium text-ink-primary">{children}</div>
    </div>
  );
}

/** A label with its value under it. */
export function Value({ label, className = "", children }: { label: ReactNode; className?: string; children: ReactNode }) {
  return (
    <div className={`min-w-0 ${className}`}>
      <div className="text-label text-ink-tertiary">{label}</div>
      <div className="mt-1 min-h-[20px] text-sm text-ink-primary">{children}</div>
    </div>
  );
}

/** A choice that reads as text with a small arrow, and saves when it changes. */
export function Choice({ value, label, onChange, empty, strong, children }: {
  value: string; label: string; onChange: (v: string) => void;
  /** Nothing is chosen: the words are lighter. */ empty?: boolean; strong?: boolean; children: ReactNode;
}) {
  return (
    <span className="relative inline-flex min-w-0 max-w-full items-center">
      <TeklySelect value={value} onChange={(e) => onChange(e.target.value)} aria-label={label}
        className={`hit44 min-w-0 max-w-full appearance-none truncate rounded border-0 bg-transparent bg-none py-0 pl-0 pr-5 text-sm leading-5 [field-sizing:content] hover:text-primary ${strong ? "font-medium" : ""} ${empty ? "text-ink-tertiary" : "text-ink-primary"}`}>
        {children}
      </TeklySelect>
      <M n="expand_more" c="pointer-events-none absolute right-0 text-base text-ink-tertiary" />
    </span>
  );
}

/** A section of the Details tab: one line above, a 16px title. */
export function SheetSection({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section aria-label={title} className="mt-7 border-t border-hairline pt-6">
      <h3 className="mb-4 text-base font-semibold text-ink-primary">{title}</h3>
      {children}
    </section>
  );
}

/** A one-line row: its name, its button, then what there is to say. `children` go under it, full width. */
export function SheetLine({ title, action, note, children }: { title: ReactNode; action?: ReactNode; note?: ReactNode; children?: ReactNode }) {
  return (
    <section className="border-t border-hairline py-3.5">
      <div className="items-center gap-x-6 sm:grid sm:grid-cols-[132px_minmax(0,1fr)]">
        <h3 className="text-sm font-medium text-ink-primary max-sm:mb-2">{title}</h3>
        <div className="flex min-w-0 gap-x-3 gap-y-2 text-label text-ink-tertiary max-sm:flex-col max-sm:items-start sm:items-center">
          {action}{note != null && <span className="min-w-0">{note}</span>}
        </div>
      </div>
      {children}
    </section>
  );
}

/** A section of the Billing tab: a 16px title with one line under it. */
export function BillSection({ title, note, children }: { title: string; note?: ReactNode; children: ReactNode }) {
  return (
    <section aria-label={title} className="mt-8">
      <div className="border-b border-hairline pb-3">
        <h3 className="text-base font-semibold text-ink-primary">{title}</h3>
        {note && <p className="mt-0.5 text-label text-ink-tertiary">{note}</p>}
      </div>
      {children}
    </section>
  );
}

/** A few short choices side by side in one outline. Pressing the chosen one again reports it too, so an
 *  answer can be taken back. */
export function Segments({ label, value, options, onChange, disabled, wide, toggle }: {
  label: string; value: string | null; options: { v: string; t: string; on?: string }[]; onChange: (v: string) => void; disabled?: boolean;
  /** Fills the row on a phone. */ wide?: boolean;
  /** Each choice is a button that can be pressed again, not one of a set that always has a choice. */ toggle?: boolean;
}) {
  return (
    <div role={toggle ? "group" : "radiogroup"} aria-label={label}
      className={`flex h-[34px] w-fit divide-x divide-hairline overflow-hidden rounded-md bg-white shadow-control max-sm:h-11 ${wide ? "max-sm:w-full" : ""}`}>
      {options.map((o) => {
        const on = value === o.v;
        return (
          <button key={o.v} type="button" disabled={disabled} onClick={() => onChange(o.v)} {...(toggle ? { "aria-pressed": on } : { role: "radio", "aria-checked": on })}
            className={`px-3 text-sm font-medium transition-colors focus-visible:z-[1] focus-visible:shadow-[inset_0_0_0_2px_rgb(var(--c-primary-text))] focus-visible:outline-none disabled:cursor-not-allowed ${wide ? "max-sm:flex-1 max-sm:px-1.5" : ""} ${on ? o.on || "bg-blue-50 text-primary" : "text-ink-primary hover:bg-slate-50"}`}>{o.t}</button>
        );
      })}
    </div>
  );
}
