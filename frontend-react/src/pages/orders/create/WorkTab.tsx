import { useState, type ReactNode } from "react";
import TeklySelect from "../../../components/TeklySelect";
import CatalogPicker from "../../../components/CatalogPicker";
import { M } from "../../../components/Shell";
import ControlButton from "../../../components/ControlButton";
import { selectOnFocus } from "../../../lib/numberField";
import type { CurItem } from "../../../hooks/useCurrencies";
import { money } from "../types";

export type LineDraft = { id: string; description: string; kind: string; price: number; ref_id?: string };
export const lineId = () => Math.random().toString(36).slice(2);
const KIND: Record<string, string> = { product: "Product", bundle: "Kit" };

// Work & parts on a job that doesn't exist yet: search, the lines so far, and what they come to.
export default function WorkTab({ lines, setLines, canOwnLine, draft, suggestions, subtotal, discount, currency }: {
  lines: LineDraft[]; setLines: (f: (ls: LineDraft[]) => LineDraft[]) => void;
  canOwnLine: boolean;
  draft?: { busy: boolean; run: () => void };     // lines drafted from what the customer reported
  suggestions: ReactNode;
  subtotal: number; discount: number;
  currency?: { code: string; set: (c: string) => void; opts: [string, string][]; doc?: CurItem; base?: string };
}) {
  const [show, setShow] = useState<"all" | "service" | "product">("all");
  const total = subtotal - discount;
  const add = (l: Omit<LineDraft, "id">) => setLines((ls) => [...ls, { id: lineId(), ...l }]);
  const edit = (id: string, change: Partial<LineDraft>) => setLines((ls) => ls.map((x) => (x.id === id ? { ...x, ...change } : x)));
  const doc = currency?.doc;
  const row = "flex items-baseline justify-between gap-4 text-sm text-ink-secondary";
  return (
    <div className="py-5">
      <div className="flex flex-wrap items-center gap-2.5">
        <div role="group" aria-label="Show in search" className="inline-flex items-center gap-0.5 rounded-md bg-slate-100 p-0.5">
          {([["all", "All"], ["service", "Services"], ["product", "Products"]] as const).map(([k, l]) => (
            <button key={k} type="button" aria-pressed={show === k} onClick={() => setShow(k)}
              className={`hit44 h-[30px] rounded px-3 text-label font-medium transition-colors max-sm:h-10 ${show === k ? "bg-white text-ink-primary shadow-control" : "text-ink-secondary hover:text-ink-primary"}`}>{l}</button>
          ))}
        </div>
        <div className="min-w-[220px] flex-1">
          <CatalogPicker key={show} type={show} label="Add work or parts" placeholder={show === "service" ? "Search a service to add" : show === "product" ? "Search a product to add" : "Search a service, product or kit"}
            onPick={(i) => add({ description: i.name, kind: i.kind, price: i.price || 0, ref_id: i.ref_id })} />
        </div>
      </div>
      <div className="mt-2.5 empty:hidden">{suggestions}</div>

      {lines.length === 0 ? (
        <div className="mt-8 text-center">
          <p className="text-md font-medium text-ink-primary">No work or parts yet</p>
          <p className="mx-auto mt-1 max-w-sm text-sm text-ink-secondary">Search above to add a service, a product or a ready-made kit. The total builds itself.</p>
        </div>
      ) : (
        <ul aria-label="Work and parts" className="mt-5 divide-y divide-slate-200 border-y border-hairline">
          {lines.map((l) => (
            <li key={l.id} className="flex items-center gap-3 py-2.5">
              <div className="min-w-0 flex-1">
                <input aria-label="Description" value={l.description} onChange={(e) => edit(l.id, { description: e.target.value })}
                  className="w-full rounded bg-transparent text-sm font-medium text-ink-primary max-sm:text-base" />
                <span className="block text-label text-ink-tertiary">{KIND[l.kind] || "Service"}</span>
              </div>
              <div className="w-28 shrink-0"><input type="number" inputMode="decimal" aria-label={`Price of ${l.description}`} value={l.price} onFocus={selectOnFocus} onChange={(e) => edit(l.id, { price: Number(e.target.value) })}
                className="glass-input block w-full text-right tabular-nums text-ink-primary" /></div>
              <button type="button" aria-label={`Remove ${l.description}`} title="Remove" onClick={() => setLines((ls) => ls.filter((x) => x.id !== l.id))}
                className="hit44 grid h-8 w-8 shrink-0 place-items-center rounded-md text-ink-tertiary hover:bg-slate-100 hover:text-rose-600"><M n="delete" c="text-base" /></button>
            </li>
          ))}
        </ul>
      )}
      <div className={`flex flex-wrap items-center gap-2.5 ${lines.length ? "mt-4" : "mt-5 justify-center"}`}>
        {canOwnLine && <ControlButton className="max-sm:h-11" icon={<M n="add" c="text-base text-ink-tertiary" />} onClick={() => add({ description: "Custom line", kind: "service", price: 0 })}>Add a line of your own</ControlButton>}
        {draft && <ControlButton className="max-sm:h-11" busy={draft.busy} icon={<M n="edit_note" c="text-base text-ink-tertiary" />} onClick={draft.run}>{draft.busy ? "Drafting…" : "Draft from the complaint"}</ControlButton>}
      </div>

      {(lines.length > 0 || currency) && (
        <div role="group" aria-label="Totals" className="ml-auto mt-7 flex w-full flex-col gap-2 sm:w-72">
          {currency && (
            <div className="flex items-center justify-between gap-4 pb-1">
              <label htmlFor="doc-currency" className="shrink-0 text-label font-medium text-ink-secondary">Currency</label>
              <TeklySelect id="doc-currency" value={currency.code} onChange={(e) => currency.set(e.target.value)} className="glass-input min-w-0 max-w-[180px] text-ink-primary">
                <option value="">Customer default</option>{currency.opts.map(([c, l]) => <option key={c} value={c}>{l}</option>)}
              </TeklySelect>
            </div>
          )}
          <div className={row}><span>Subtotal</span><span className="tabular-nums text-ink-primary">{money(subtotal)}</span></div>
          {discount !== 0 && <div className={row}><span>{discount > 0 ? "Customer discount" : "Customer price level"}</span><span className="tabular-nums text-ink-primary">{discount > 0 ? "−" : "+"}{money(Math.abs(discount))}</span></div>}
          <div className="flex items-baseline justify-between gap-4 border-t border-hairline pt-2.5"><span className="text-sm font-semibold text-ink-primary">Total <span className="font-normal text-ink-tertiary">before tax</span></span>
            <span className="text-xl font-semibold tabular-nums tracking-tight text-ink-primary">{money(total)}</span></div>
          {doc && currency?.base && doc.code !== currency.base && (
            <div className={row}><span className="text-label text-ink-tertiary">In {doc.code} (1 {doc.code} = {doc.rate} {currency.base})</span>
              <span className="tabular-nums text-ink-primary">{money(doc.rate ? total / doc.rate : total, doc.symbol)}</span></div>
          )}
        </div>
      )}
    </div>
  );
}
