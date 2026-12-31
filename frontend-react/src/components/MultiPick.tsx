import { useState } from "react";
import { ChevronDown } from "lucide-react";
import FloatingMenu from "./FloatingMenu";

// Several choices from a short list, in the height of one field: "Charger, Case". Opens a list of
// tick boxes; it stays open while ticking.
export default function MultiPick({ id, label, options, value, onChange, disabled }: {
  id: string; label: string; options: string[]; value: string[]; onChange: (v: string[]) => void; disabled?: boolean;
}) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <button type="button" id={id} data-multi={id} disabled={disabled} aria-haspopup="true" aria-expanded={open} aria-label={`${label}: ${value.join(", ") || "none chosen"}`}
        onClick={() => setOpen((o) => !o)}
        className={`glass-input flex w-full items-center justify-between gap-2 text-left ${value.length ? "text-ink-primary" : "is-empty"}`}>
        <span className="truncate">{value.join(", ") || "None chosen"}</span>
        <ChevronDown size={16} className="shrink-0 text-ink-tertiary" aria-hidden />
      </button>
      {open && (
        <FloatingMenu anchorSel={`[data-multi="${id}"]`} onClose={() => setOpen(false)} width={260}>
          <div role="group" aria-label={label}>
            {options.map((o) => (
              <label key={o} className="flex min-h-[36px] cursor-pointer items-center gap-2 rounded-md px-2 text-sm text-ink-primary hover:bg-slate-50 max-sm:min-h-[44px]">
                <input type="checkbox" checked={value.includes(o)} onChange={(e) => onChange(e.target.checked ? [...value, o] : value.filter((x) => x !== o))} />{o}
              </label>
            ))}
            {!options.length && <p className="px-2 py-1.5 text-sm text-ink-tertiary">No options yet</p>}
          </div>
        </FloatingMenu>
      )}
    </>
  );
}
