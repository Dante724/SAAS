import type { ReactNode } from "react";
import { M } from "../../../components/Shell";

const ICON = "hit44 grid h-[34px] w-[34px] shrink-0 place-items-center rounded-md text-ink-tertiary hover:bg-slate-100 max-sm:h-11 max-sm:w-11";

/** One of several items on a new job: a row, or, when it is the one being filled in, its fields under its name. */
export default function ItemRow({ n, name, number, wrong, open, onOpen, onRemove, children }: {
  n: number; name: string; number: string; wrong: string; open: boolean; onOpen: () => void; onRemove: () => void; children?: ReactNode;
}) {
  const badge = <span className="grid h-7 w-7 shrink-0 place-items-center rounded-md bg-slate-100 text-xs font-medium text-ink-secondary">{n}</span>;
  const remove = <button type="button" onClick={onRemove} aria-label={`Remove item ${n}, ${name}`} title="Remove" className={`${ICON} hover:text-rose-600`}><M n="delete" c="text-base" /></button>;
  if (open) return (
    <li aria-current="true" className="border-b border-hairline pb-4">
      <div className="flex items-center gap-3 py-3">{badge}<span tabIndex={-1} data-item-head className="min-w-0 flex-1 truncate rounded text-sm font-medium text-ink-primary"><span className="sr-only">Item {n}, </span>{name}</span>{remove}</div>
      {children}
    </li>
  );
  return (
    <li className="flex items-center gap-1 border-b border-hairline">
      <button type="button" onClick={onOpen} aria-label={`Edit item ${n}, ${name}, ${number}`} className="group flex min-w-0 flex-1 items-center gap-3 rounded-md py-[11px] text-left">
        {badge}
        <span className="min-w-0 flex-1">
          <span className="block truncate text-sm font-medium text-ink-primary group-hover:text-primary">{name}</span>
          <span className="block truncate text-label text-ink-tertiary"><span className="sm:hidden">{number}{wrong && " · "}</span>{wrong || <span className="max-sm:hidden">No problem noted</span>}</span>
        </span>
        <span className="shrink-0 text-label tabular-nums text-ink-secondary max-sm:hidden">{number}</span>
        <span className={`${ICON} max-sm:hidden`}><M n="edit" c="text-base" /></span>
      </button>
      {remove}
    </li>
  );
}
