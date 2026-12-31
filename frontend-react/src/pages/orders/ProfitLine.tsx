import { laborText } from "../../lib/labor";
import { money } from "./types";

// P2-13: a closed job's profit, as one sentence. Every figure comes from the server
// (services/profit.job_figures, the maths every profit screen uses); nothing is worked out here.
// The server only sends `profit_line` to people who may see profit, so there is nothing to hide.
export type ProfitLineData = { price: number | string; parts: number | string; labour: number | string; commission: number | string; profit: number | string; lost_money: boolean };

const n = (v: number | string) => Number(v) || 0;

/** "Price £180 − parts £62 − labour £35 = £83 profit" (commission only when there is some). */
export function profitSentence(p: ProfitLineData, sym?: string): string {
  // whole amounts read "£180"; once any figure has pence, all show them ("£62.50", never "£62.5")
  const cents = [p.price, p.parts, p.labour, p.commission, p.profit].some((v) => Math.round(n(v) * 100) % 100 !== 0);
  const m = (v: number | string) => money(Math.abs(n(v)), sym, cents);
  const terms = [`Price ${m(p.price)}`, `parts ${m(p.parts)}`, `${laborText("labour")} ${m(p.labour)}`];
  if (n(p.commission)) terms.push(`commission ${m(p.commission)}`);
  const result = n(p.profit) < 0 ? `${m(p.profit)} loss` : `${m(p.profit)} profit`;
  return `${terms.join(" − ")} = ${result}`;
}

export default function ProfitLine({ data, sym }: { data: ProfitLineData; sym?: string }) {
  const loss = data.lost_money;
  return (
    <div data-testid="profit-line" className={`rounded-md border px-4 py-3 text-sm ${loss ? "border-rose-200 bg-rose-50/60" : "border-emerald-200 bg-emerald-50/50"}`}>
      <div className="text-label font-semibold text-ink-secondary">{loss ? "This job lost money" : "Job profit"}</div>
      <div className={`mt-0.5 font-semibold tabular-nums ${loss ? "text-rose-700" : "text-ink-primary"}`}>{profitSentence(data, sym)}</div>
      <div className="mt-1 text-label text-ink-tertiary">Before tax and running costs like rent. Same figures as Reports › Work order profitability.</div>
    </div>
  );
}
