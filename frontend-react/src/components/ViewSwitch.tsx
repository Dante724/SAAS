import { M } from "./Shell";

// Table / board / calendar: one 34px control in the work order's look. Only the colour changes with the choice.
export default function ViewSwitch<T extends string>({ label, views, value, onChange, tight = false }: {
  label: string; views: { id: T; label: string; icon?: string }[]; value: T; onChange: (id: T) => void;
  /** Icons only between phone width and 1440px, for a full toolbar. */
  tight?: boolean;
}) {
  return (
    <div role="group" aria-label={label} className="inline-flex h-[34px] max-w-full shrink-0 items-center gap-0.5 rounded-md bg-white p-[3px] shadow-control max-sm:h-11">
      {views.map((v) => (
        <button key={v.id} type="button" title={tight ? v.label : undefined} aria-label={tight ? v.label : undefined} aria-pressed={value === v.id} onClick={() => onChange(v.id)}
          className={`hit44 inline-flex h-full items-center gap-1.5 whitespace-nowrap rounded px-2.5 text-sm font-medium transition-colors ${value === v.id ? "bg-slate-100 text-ink-primary" : "text-ink-tertiary hover:text-ink-primary"}`}>
          {v.icon && <M n={v.icon} c="text-base max-sm:hidden" />}{tight ? <span className="sm:max-[1439px]:hidden">{v.label}</span> : v.label}
        </button>
      ))}
    </div>
  );
}
