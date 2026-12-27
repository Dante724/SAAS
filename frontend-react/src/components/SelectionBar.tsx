import type { ReactNode } from "react";
import { IconButton } from "./Button";
import { M } from "./Shell";

/** The bulk buttons, shown in the heading row while rows are ticked. The h-4 box is as tall as one
    heading, so the row keeps its height and the list below never moves; the buttons overlap its padding. */
export default function SelectionBar({ count, onClear, label, hint, children }: { count: number; onClear: () => void; label: string; hint?: ReactNode; children: ReactNode }) {
  return (
    <div role="region" aria-label={label} className="h-4 flex items-center gap-2 whitespace-nowrap">
      <span className="text-ink-primary tabular-nums pr-1">{count} selected</span>
      {children}
      {hint && <span className="hidden xl:inline font-normal text-ink-tertiary pl-1">{hint}</span>}
      <IconButton label="Clear selection" size="sm" onClick={onClear} className="ml-auto" icon={<M n="close" c="text-sm" />} />
    </div>
  );
}
