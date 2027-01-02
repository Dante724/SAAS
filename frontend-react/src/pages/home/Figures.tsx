import { wholeMoney as money } from "./words";
import { accountSymbol } from "../orders/types";
import { BlockFailed, Card, NumLink, Sk } from "./parts";
import { links } from "./links";
import { failed, type Overview } from "./types";

export type Figure = { id: string; label: string; value: string; to: string; hint?: string };

/** The right-now figures this person may see. Each opens the list it counts. */
export function figureList(o: Overview, extras: { urgent: boolean; accounts: boolean }): Figure[] {
  const out: Figure[] = [];
  const j = o.jobs && !failed(o.jobs) ? o.jobs : null, c = o.to_collect && !failed(o.to_collect) ? o.to_collect : null, a = o.accounts && !failed(o.accounts) ? o.accounts : null;
  if (j) {
    out.push({ id: "waiting", label: "Waiting to start", value: String(j.waiting_to_start), to: links.group("new") });
    out.push({ id: "working", label: "Being worked on", value: String(j.in_progress), to: links.group("in_progress") });
    out.push({ id: "ready", label: "Ready for pickup", value: String(j.ready), to: links.group("ready") });
    if (extras.urgent) out.push({ id: "urgent", label: "Urgent", value: String(j.urgent), to: links.quick("urgent") });
  }
  if (c) out.push({ id: "collect", label: "To collect", value: money(Math.round(c.amount)), to: c.to || links.invoices("unpaid") });
  if (a && extras.accounts) out.push({ id: "accounts", label: "In your accounts", value: money(a.total), to: links.finance(),
    hint: `${money(a.cash)} cash, ${money(a.bank)} bank${a.unconverted?.length ? `. Not included, no exchange rate: ${a.unconverted.map((u) => money(u.amount, accountSymbol(u.code))).join(", ")}. Add a rate in Settings › Currencies.` : ""}` });
  return out;
}

export default function Figures({ overview, loading, error, onRetry, extras, wide }: { overview: Overview | null; loading: boolean; error: boolean; onRetry: () => void; extras: { urgent: boolean; accounts: boolean }; wide?: boolean }) {
  const anyFailed = !!overview && [overview.jobs, overview.to_collect, extras.accounts ? overview.accounts : undefined].some((b) => failed(b));
  if (error || (anyFailed && overview && figureList(overview, extras).length === 0)) return <Card label="Right now"><BlockFailed what="The figures" onRetry={onRetry} className="py-4" /></Card>;
  const figs = overview ? figureList(overview, extras) : [];
  if (!loading && !figs.length) return null;
  const n = loading ? 4 : figs.length;
  // Two across beside the rings; in one row when it has the full width. An odd one out spans the row.
  const cols = wide ? (n >= 4 ? "grid-cols-2 sm:grid-cols-4" : n === 3 ? "grid-cols-3" : n === 2 ? "grid-cols-2" : "grid-cols-1") : n === 1 ? "grid-cols-1" : "grid-cols-2";
  // Thin lines between the figures, none around the outside.
  const line = (i: number) => (wide ? (i > 0 ? "sm:border-l max-sm:[&:nth-child(even)]:border-l max-sm:[&:nth-child(n+3)]:border-t" : "") : `${i % 2 === 1 ? "border-l" : ""} ${i >= 2 ? "border-t" : ""}`);
  return (
    <Card label="Right now" className={`grid h-full overflow-hidden ${cols}`}>
      {loading ? [0, 1, 2, 3].map((i) => <div key={i} className={`border-hairline px-[18px] py-2.5 ${line(i)}`} aria-busy="true"><Sk className="my-1 h-3 w-24" /><Sk className="my-1 h-5 w-14" /></div>)
        : figs.map((f, i) => (
          <NumLink key={f.id} to={f.to} label={`${f.label}: ${f.value}. Open the list`} className={`flex flex-col justify-center border-hairline px-[18px] py-2.5 hover:bg-slate-50 ${line(i)} ${!wide && n % 2 === 1 && i === n - 1 ? "col-span-2" : ""}`}>
            <span className="block truncate text-label text-ink-tertiary">{f.label}</span>
            <span className="block truncate text-lg font-semibold leading-6 tabular-nums text-ink-primary" title={f.value}>{f.value}</span>
            {f.hint && <span className="block text-xs text-ink-tertiary">{f.hint}</span>}
          </NumLink>
        ))}
      {anyFailed && <p role="alert" className="col-span-full bg-white px-[18px] py-2 text-label text-ink-secondary">Some figures didn't load. <button type="button" onClick={onRetry} className="hit44 font-medium text-primary hover:underline">Try again</button></p>}
    </Card>
  );
}
