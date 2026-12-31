import { createContext, useContext, type CSSProperties, type ReactNode } from "react";

// The columns every line, kit and heading of Work & parts shares, so all amounts line up:
// name | qty | price | total | remove. On a phone the name and total sit on one row, and the
// quantity and the remove button on the next.
type Cols = { prices: boolean; remove: boolean; grid: string; style: CSSProperties };
const Ctx = createContext<Cols>({ prices: true, remove: true, grid: "", style: {} });
export const useColumns = () => useContext(Ctx);

export function Columns({ prices, remove, longest, children }: {
  prices: boolean; /** Someone can remove a line here. */ remove: boolean; /** Characters in the longest amount. */ longest: number; children: ReactNode;
}) {
  const desk = prices ? (remove ? "sm:grid-cols-[minmax(0,1fr)_56px_var(--money)_var(--money)_40px]" : "sm:grid-cols-[minmax(0,1fr)_56px_var(--money)_var(--money)]")
    : remove ? "sm:grid-cols-[minmax(0,1fr)_64px_40px]" : "sm:grid-cols-[minmax(0,1fr)_64px]";
  return (
    <Ctx.Provider value={{ prices, remove, grid: `grid grid-cols-[minmax(0,1fr)_auto_auto] ${desk}`, style: { "--money": `max(96px, calc(${longest}ch + 20px))` } as CSSProperties }}>
      {children}
    </Ctx.Provider>
  );
}

const HEAD = "text-right text-label font-normal text-ink-tertiary max-sm:hidden";

/** A part of the tab ("Work", "Parts"): its name with the column names beside it, and a thin line under. */
export function LineSection({ title, note, children }: { title: string; note?: ReactNode; children: ReactNode }) {
  const { prices, remove, grid, style } = useColumns();
  return (
    <section aria-label={title} className="mt-7">
      <div style={style} className={`${grid} items-baseline border-b border-hairline pb-3 text-sm`}>
        <h3 className="min-w-0 truncate text-base font-semibold text-ink-primary max-sm:col-span-3">{title}{note && <span className="ml-2 text-label font-normal text-ink-tertiary">{note}</span>}</h3>
        <span className={HEAD}>Qty</span>
        {prices && <><span className={HEAD}>Price</span><span className={HEAD}>Total</span></>}
        {remove && <span className="max-sm:hidden" />}
      </div>
      {children}
    </section>
  );
}
