import { M } from "./Shell";
import { nounFor, pageNumbers } from "../lib/pager";

// Shared client-side numbered pager (default 50/page). Shows "Showing X–Y of N {noun}"
// and ‹ 1 2 … N › with ellipsis truncation. Page numbers hide when there's only one page.
// Page-number sequence is the pure, tested pageNumbers() in lib/pager.ts.
export default function Pager({ total, page, pageSize, onPage, noun, sheet = false }:
  { total: number; page: number; pageSize: number; onPage: (p: number) => void; noun: string;
    /** The work order's look: no band, 34px pages with a 1px ring. */
    sheet?: boolean }) {
  const pages = Math.max(1, Math.ceil(total / pageSize));
  const from = total === 0 ? 0 : (page - 1) * pageSize + 1;
  const to = Math.min(total, page * pageSize);
  const nums = pageNumbers(page, pages);
  const cell = `min-w-[34px] h-[34px] px-2 flex items-center justify-center transition-colors ${sheet ? "hit44 rounded-md text-sm font-medium" : "rounded-lg border text-xs font-semibold"}`;
  const off = sheet ? "bg-white text-ink-primary shadow-control hover:bg-slate-50" : "border-slate-200 bg-white text-ink-secondary hover:bg-slate-50";
  const on = sheet ? "bg-primary text-white shadow-control-main" : "border-primary bg-primary text-white shadow-clay-sm";
  return (
    <div className={`flex flex-wrap items-center justify-between gap-3 border-t py-3 text-ink-tertiary ${sheet ? "border-hairline px-4 text-label" : "border-slate-100 bg-slate-50/60 px-5 text-xs"}`}>
      <div>Showing <span className="font-semibold text-ink-primary tabular-nums">{from}–{to}</span> of <span className="font-semibold text-ink-primary tabular-nums">{total}</span> {nounFor(total, noun)}</div>
      {pages > 1 && (
        <div className="flex items-center gap-1">
          <button disabled={page <= 1} onClick={() => onPage(page - 1)} aria-label="Previous page" className={`${cell} ${off} disabled:opacity-40 disabled:hover:bg-white disabled:cursor-default`}><M n="chevron_left" c="text-sm" /></button>
          {nums.map((n, i) => n === "…"
            ? <span key={`e${i}`} className="px-1 select-none text-ink-tertiary">…</span>
            : <button key={n} onClick={() => onPage(n)} aria-current={n === page ? "page" : undefined} className={`${cell} tabular-nums ${n === page ? on : off}`}>{n}</button>)}
          <button disabled={page >= pages} onClick={() => onPage(page + 1)} aria-label="Next page" className={`${cell} ${off} disabled:opacity-40 disabled:hover:bg-white disabled:cursor-default`}><M n="chevron_right" c="text-sm" /></button>
        </div>
      )}
    </div>
  );
}
