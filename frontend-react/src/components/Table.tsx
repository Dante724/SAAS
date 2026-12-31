import { type ReactNode, type ThHTMLAttributes, type TdHTMLAttributes, useState, useMemo, useCallback } from "react";
import { ChevronDown, ChevronUp } from "lucide-react";
import { nounFor } from "../lib/pager";
import { money } from "../pages/orders/types";

// Shared table pieces. Header cells all look the same; number and money columns are right-aligned
// with tabular digits in both the header and the cells, so totals line up.
export const tableClass = "w-full text-left border-collapse text-xs";
export const theadRowClass = "bg-slate-50/80 border-b border-slate-200 text-ink-tertiary text-xs font-semibold";

export function Th({ num = false, className = "", ...rest }: ThHTMLAttributes<HTMLTableCellElement> & { num?: boolean }) {
  return <th className={`py-3 px-4 ${num ? "text-right" : ""} ${className}`} {...rest} />;
}

export function Td({ num = false, className = "", ...rest }: TdHTMLAttributes<HTMLTableCellElement> & { num?: boolean }) {
  return <td className={`py-3 px-4 ${num ? "text-right tabular-nums whitespace-nowrap" : ""} ${className}`} {...rest} />;
}

// An amount in the shop's currency: tabular digits, minus sign before the symbol, whole units unless
// `cents` (money that is never a whole number, like a unit cost).
export function Money({ value, symbol, cents = false, className = "" }: { value?: number | null; symbol?: string; cents?: boolean; className?: string }): ReactNode {
  return <span className={`tabular-nums whitespace-nowrap ${className}`}>{money(value ?? 0, symbol, cents)}</span>;
}

export type SortDir = "asc" | "desc" | null;

// The arrow beside a sortable column's name (DataTable). It shows on hover or keyboard focus until
// that column is the one sorted by.
export function SortArrow({ active, dir }: { active: boolean; dir: SortDir }) {
  const Icon = active && dir === "desc" ? ChevronDown : ChevronUp;
  return <Icon size={12} aria-hidden="true" className={active ? "text-primary" : "text-ink-tertiary opacity-0 group-hover/sh:opacity-100 group-focus-visible/sh:opacity-100"} />;
}

// ---------------------------------------------------------------------------
// useClientSort — sort an array in the browser by a getter function per field.
// ---------------------------------------------------------------------------
export function useClientSort<T>(defaults?: { field: string | null; dir: SortDir }) {
  const [field, setField] = useState<string | null>(defaults?.field ?? null);
  const [dir, setDir] = useState<SortDir>(defaults?.dir ?? null);

  const onSort = useCallback((f: string, d: SortDir) => {
    if (d === null) { setField(null); setDir(null); }
    else { setField(f); setDir(d); }
  }, []);

  const sort = useMemo(() => ({ field, dir }), [field, dir]);

  function sorted(rows: T[], getter: (row: T, field: string) => unknown): T[] {
    if (!field || !dir) return rows;
    const copy = [...rows];
    copy.sort((a, b) => {
      const rawA = getter(a, field), rawB = getter(b, field);
      if (rawA == null && rawB == null) return 0;
      if (rawA == null) return 1;
      if (rawB == null) return -1;
      const va = typeof rawA === "string" ? rawA.toLowerCase() : rawA;
      const vb = typeof rawB === "string" ? rawB.toLowerCase() : rawB;
      if ((va as any) < (vb as any)) return dir === "asc" ? -1 : 1;
      if ((va as any) > (vb as any)) return dir === "asc" ? 1 : -1;
      return 0;
    });
    return copy;
  }

  return { sort, onSort, sorted };
}

// ---------------------------------------------------------------------------
// TableCount — "Total — N" footer for tables without a Pager.
// ---------------------------------------------------------------------------
export function TableCount({ total, noun, note }: { total: number; noun: string; note?: string | false }) {
  return (
    <div className="px-5 py-2.5 bg-slate-50/60 border-t border-slate-100 text-xs text-ink-tertiary">
      Total — <span className="font-semibold text-ink-primary tabular-nums">{total}</span> {nounFor(total, noun)}{note && `, ${note}`}
    </div>
  );
}
