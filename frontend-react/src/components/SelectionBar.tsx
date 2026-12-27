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
      <IconButton label="Clear selection" size="sm" onClick={onClear} className="xl:ml-auto" icon={<M n="close" c="text-sm" />} />
    </div>
  );
}

/** For a table that sizes its columns from its headings: the headings stay in place, unseen, and the bar lies
    over them, so the columns keep their widths. Put it in a heading of a row with pickingRowClass, but not in a
    first heading without a tick box: narrow screens pin that one, and the bar would be pinned with it. */
export function SelectionBarOverlay({ children }: { children: ReactNode }) {
  return <div className="visible absolute inset-y-0 left-12 right-3 grid content-center">{children}</div>;
}
export const pickingRowClass = "relative [&>th+th]:invisible";
