// The profit and loss as one statement: each line's amount, and how much of sales it is.
import { type ReactNode } from "react";
import { money } from "../orders/types";
import { Bar, Panel, Stat, STRIP } from "../timesheets/parts";
import { dayRange, notCounted, revenueMarks, type PnlFootnote } from "./pnl";

const pct = (n: number, of: number) => of > 0 ? `${Math.round((n / of) * 1000) / 10}%` : "";

function Line({ label, n, of, less, total, tone }: { label: ReactNode; n: number; of: number; less?: boolean; total?: boolean; tone?: string }) {
  const share = of > 0 ? Math.max(0, n) / of : 0;
  return (
    <div className={`grid grid-cols-[minmax(0,1fr)_auto] items-center gap-x-4 px-4 py-3 text-sm sm:grid-cols-[minmax(0,1fr)_140px_56px_120px] ${total ? "font-semibold text-ink-primary" : "text-ink-secondary"}`}>
      <span>{label}</span>
      <Bar parts={[{ share, cls: less ? "bg-slate-400" : "bg-primary" }]} className="max-sm:hidden" />
      <span className="text-right text-label font-normal tabular-nums text-ink-tertiary max-sm:hidden">{pct(n, of)}</span>
      <span className={`text-right tabular-nums ${tone || (total ? "" : "font-medium text-ink-primary")}`}>{money(less ? -n : n)}</span>
    </div>
  );
}

export default function ProfitLoss({ pnl, pack }: { pnl: any; pack: any }) {
  const net = Number(pnl.net_profit) || 0, rev = Number(pnl.revenue) || 0;
  const tone = net < 0 ? "text-rose-600" : net > 0 ? "text-emerald-700" : "";
  const word = net > 0 ? "You made money" : net < 0 ? "You lost money" : "Nothing made or lost";
  return (
    <>
      <div className={`${STRIP} grid-cols-2 lg:grid-cols-4`}>
        <Stat label="Net revenue" value={money(rev)} hint={`${pnl.invoice_count} ${pnl.invoice_count === 1 ? "invoice" : "invoices"}`} />
        <Stat label="Gross profit" value={money(pnl.gross_profit)} bad={pnl.gross_profit < 0} hint={rev > 0 ? `${pnl.gross_margin_pct}% of revenue` : rev < 0 ? "More refunded than earned" : "Nothing sold in these dates"} />
        <Stat label="Expenses and fees" value={money((pnl.opex || 0) + (pnl.fees || 0))} hint="Running the shop" />
        <Stat label="Net profit" value={money(net)} bad={net < 0} hint={rev > 0 ? `${word} · ${pnl.net_margin_pct}% margin` : word} />
      </div>
      <Panel title="Statement" note={[dayRange(pnl.date_from, pnl.date_to), pnl.location_name].filter(Boolean).join(" · ")}>
        <div className="divide-y divide-[rgb(var(--c-hairline))]">
          <Line label={<>Net revenue{revenueMarks(pnl).map((f) => <sup key={f.marker} className="ml-0.5 font-semibold text-primary" aria-label="See note below">{f.marker}</sup>)}</>} n={rev} of={rev} />
          <Line label="Cost of parts" n={pnl.cogs || 0} of={rev} less />
          <Line label="Gross profit" n={pnl.gross_profit || 0} of={rev} total />
          <Line label="Operating expenses" n={pnl.opex || 0} of={rev} less />
          <Line label="Card and online fees" n={pnl.fees || 0} of={rev} less />
          <Line label="Net profit" n={net} of={rev} total tone={tone} />
        </div>
        <div className="space-y-1.5 border-t border-hairline px-4 py-3 text-label text-ink-tertiary">
          <p className="flex justify-between gap-4"><span>Tax collected, not counted as revenue</span><span className="tabular-nums">{money(pnl.tax_collected)}</span></p>
          {(pnl.footnotes || []).map((f: PnlFootnote) => <p key={f.marker} className="text-ink-secondary" data-testid="pnl-footnote"><span className="mr-1 font-semibold text-primary">{f.marker}</span>{f.text}</p>)}
          {pnl.unconverted?.length > 0 && <p className="text-amber-800">{notCounted(pnl.unconverted)}</p>}
          <p>Revenue is finished jobs, counter sales and invoices made by hand, without tax. Expenses count when they are paid.{pack?.currency_code ? ` Amounts in ${pack.currency_code}.` : ""}</p>
        </div>
      </Panel>
    </>
  );
}
