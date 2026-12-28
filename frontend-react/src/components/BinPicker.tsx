import { useEffect, useId, useRef, useState, type InputHTMLAttributes } from "react";
import TeklySelect from "./TeklySelect";
import { useHeldBins } from "../hooks/useBins";
import { binsBlock, chosen, fitPicks, otherBins, pickedQty, pickProblem, picksLabel, placeName, type Bin, type BinPick, type HeldBin } from "../lib/stockBins";

const linkBtn = "h-8 max-sm:h-11 px-2 -mr-2 rounded-lg text-xs font-semibold text-primary hover:bg-primary/5 disabled:opacity-50 disabled:cursor-not-allowed";

/** One bin's quantity. What is typed stays as typed ("0.0" on the way to "0.05") while it still means `n`. */
function QtyBox({ n, whole, onChange, ...rest }: { n: number; whole?: boolean; onChange: (n: number) => void } & Omit<InputHTMLAttributes<HTMLInputElement>, "onChange">) {
  const [text, setText] = useState("");
  return <input {...rest} type="number" min={0} step={whole ? 1 : "any"} inputMode={whole ? "numeric" : "decimal"} placeholder="0"
    value={text !== "" && Number(text) === n ? text : n || ""}
    onChange={(e) => { setText(e.target.value); onChange(Math.max(0, Number(e.target.value) || 0)); }} onBlur={() => setText("")} />;
}

/**
 * Which bins a line's stock comes out of. One place is just named. Several get a quantity box each,
 * filled in the order the server would use; the line's quantity follows what is typed here.
 * `folded` (the till) shows one line and opens on Change.
 */
export default function BinPicker({ held, picks, qty, onChange, label, folded = false, disabled = false, fixed = false }: {
  held: HeldBin[]; picks: BinPick[]; qty: number;
  onChange: (picks: BinPick[]) => void;
  label: string;                       // the product, for the boxes' accessible names
  folded?: boolean; disabled?: boolean;
  fixed?: boolean;                     // the quantity can't change here, only where it comes from
}) {
  const [opened, setOpen] = useState(!folded);
  const id = useId();
  const total = held.reduce((n, h) => n + h.available, 0);
  const problem = pickProblem(held, picks, qty);
  const instead = problem ? otherBins(held, picks, qty) : null;    // the same quantity from the bins that have it
  const whyRef = useRef<HTMLDivElement>(null);      // the till's cart scrolls: bring the reason into view
  useEffect(() => { if (folded && problem) whyRef.current?.scrollIntoView?.({ block: "nearest" }); }, [folded, problem]);
  const why = problem && !disabled ? (
    <div ref={whyRef} className="flex flex-wrap items-center gap-x-2">
      <p role="alert" className="text-xs text-rose-700">{problem}</p>
      {instead && <button type="button" className={linkBtn.replace("-mr-2", "-ml-2")} onClick={() => onChange(instead.picks)}>{`Take ${instead.label}`}</button>}
    </div>
  ) : null;
  const open = opened || (!!problem && !disabled);      // a short bin shows the other ones
  const set = (h: HeldBin, n: number) => onChange(held
    .map((x) => ({ bin_id: x.bin_id, qty: x.bin_id === h.bin_id ? n : picks.find((p) => p.bin_id === x.bin_id)?.qty || 0 }))
    .filter((p) => p.qty > 0));

  if (held.length === 0) return <p className="mt-2 text-xs text-rose-700" role="alert">None in stock at this location.</p>;
  if (held.length === 1) return (
    <div className="mt-2 space-y-1 text-xs">
      <p className="text-ink-secondary">{held[0].bin_id ? <>From <b className="font-semibold text-ink-primary">{placeName(held[0])}</b></> : "Not in a bin"}<span className="text-ink-tertiary tabular-nums"> · {held[0].available} there</span></p>
      {why}
    </div>
  );
  return (
    <div className={`text-xs ${folded ? "mt-1 -mb-1.5" : "mt-2"}`} role="group" aria-label={`Bins for ${label}`}>
      <div className="flex items-center justify-between gap-2 min-h-8">
        {open
          ? <span className="text-ink-secondary">Taking <b className="font-semibold text-ink-primary tabular-nums">{pickedQty(picks)}</b> of {total}</span>
          : <span className="min-w-0 text-ink-secondary">{picks.length ? <>From <b className="font-semibold text-ink-primary">{picksLabel(held, picks)}</b></> : "No bin chosen"}</span>}
        {!disabled && <span className="flex shrink-0 gap-1">
          {open && !fixed && <button type="button" className={linkBtn} disabled={pickedQty(picks) === total}
            onClick={() => onChange(held.map((h) => ({ bin_id: h.bin_id, qty: h.available })))}>Add all</button>}
          {folded && <button type="button" className={linkBtn} aria-expanded={open} disabled={!!problem} onClick={() => setOpen(!open)}>{open ? "Done" : "Change"}</button>}
        </span>}
      </div>
      {open && <div className="divide-y divide-slate-100 border-t border-slate-100">
        {held.map((h) => {
          const n = picks.find((p) => p.bin_id === h.bin_id)?.qty || 0;
          const key = `${id}-${h.bin_id || "loose"}`;
          return (
            <div key={key} className="flex items-center gap-2 py-1.5">
              <label htmlFor={key} className={`flex-1 min-w-0 truncate ${n > 0 ? "font-semibold text-ink-primary" : "text-ink-secondary"}`}>{placeName(h)}</label>
              <QtyBox id={key} n={n} whole={h.whole} max={h.available} disabled={disabled}
                aria-label={`${label} from ${h.bin_id ? placeName(h) : "outside a bin"}`} aria-invalid={n > h.available}
                onChange={(v) => set(h, v)}
                className={`glass-input w-20 h-9 max-sm:h-11 rounded-xl px-3 text-xs text-right tabular-nums ${n > h.available ? "!border-rose-400" : ""}`} />
              <span className="w-12 text-ink-tertiary tabular-nums">of {h.available}</span>
            </div>
          );
        })}
      </div>}
      {why}
    </div>
  );
}

/** `mine` is what the person last chose, and for which product and place: it outlives a cleared
 *  quantity, so retyping the number brings the same bins back. */
export type PickedLine = { picks: BinPick[]; problem: string | null; mine?: { at: string; picks: BinPick[] } };

/** The picker for a document line: loads where the product is, fills the boxes for the line's quantity
 *  and reports the picks, and what is wrong with them, up to the form. */
export function LineBins({ partId, locationId, qty, value, onPicked, onQty, label, warehouseId, reload }: {
  partId: string; locationId: string; qty: number; value?: PickedLine;
  onPicked: (v: PickedLine | undefined) => void; onQty?: (n: number) => void; label: string;      // no onQty: the quantity is fixed
  warehouseId?: string;
  reload?: number;                     // changed after a refused save: look at the shelves again
}) {
  const { held, failed, retry } = useHeldBins(partId, locationId, warehouseId, reload);
  const heldKey = held ? held.map((h) => `${h.bin_id}:${h.available}`).join() : "";
  const at = [partId, locationId, warehouseId].join("|");
  const mine = value?.mine?.at === at ? value.mine : undefined;
  const report = (picks: BinPick[], n: number, own = mine) => onPicked({ picks, problem: binsBlock(held || [], picks, n), mine: own });
  useEffect(() => {
    if (failed) { onPicked({ picks: [], problem: null, mine }); return; }    // the server picks the bins
    if (!held) { onPicked({ picks: [], problem: "The bins haven't loaded yet.", mine }); return; }
    // Same quantity: what was chosen stays, so a bin emptied meanwhile says so instead of being swapped.
    report(mine && Math.abs(pickedQty(mine.picks) - qty) < 1e-9 ? mine.picks : fitPicks(mine?.picks, held, qty), qty);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [heldKey, !held, failed, qty]);
  if (failed) return <p role="alert" className="mt-2 text-xs text-rose-700">Couldn't load the bins for {label}, so they'll be picked for you. <button type="button" onClick={retry} className="font-semibold underline">Try again</button></p>;
  if (!held) return <p className="mt-2 text-xs text-ink-tertiary">Loading bins…</p>;
  return <BinPicker held={held} picks={value?.picks || []} qty={qty} label={label} fixed={!onQty}
    onChange={(picks) => {      // clearing the last box keeps the quantity while the person types
      const n = (onQty && pickedQty(picks)) || qty;
      report(picks, n, picks.length ? { at, picks } : mine); if (n !== qty) onQty?.(n);
    }} />;
}

/** The value a line starts with when bins were already chosen for it (a transfer draft). */
export const chosenBefore = (partId: string, locationId: string, picks: BinPick[]): PickedLine =>
  ({ picks: [], problem: null, ...(chosen(picks) ? { mine: { at: [partId, locationId, undefined].join("|"), picks: picks.map(({ bin_id, qty }) => ({ bin_id, qty })) } } : {}) });

/** Why a form's lines can't be saved because of their bins, or null. Serialized units need no pick. */
export function binsProblem(lines: { name: string; bins?: PickedLine }[]): string | null {
  for (const l of lines) {
    if (!l.bins) return `The bins for ${l.name} haven't loaded yet.`;
    if (l.bins.problem) return `${l.name}: ${l.bins.problem}`;
  }
  return null;
}

/** The bin stock goes into. "" is what the server does by itself: `auto` says where that is. */
export function BinSelect({ bins, value, onChange, auto, className = "", ...rest }: {
  bins: Bin[]; value: string; onChange: (id: string) => void; auto?: string; className?: string; id?: string; "aria-label"?: string;
}) {
  const def = bins.find((b) => b.is_default);
  return (
    <TeklySelect {...rest} value={!auto && value === def?.id ? "" : value} onChange={(e) => onChange(e.target.value)} className={className || "w-full glass-input rounded-xl px-3 py-2 text-xs"}>
      <option value="">{auto || (def ? `${def.name} (default)` : "No bin")}</option>
      {bins.filter((b) => auto || !b.is_default).map((b) => <option key={b.id} value={b.id}>{b.name}</option>)}
    </TeklySelect>
  );
}
