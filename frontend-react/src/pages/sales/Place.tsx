// Where the counter sells from. With one branch there is nothing to say. A branch picked in the top bar is
// the place; with "All locations" a quiet line names it, and it can be changed there.
import { useState } from "react";
import FloatingMenu from "../../components/FloatingMenu";
import { M } from "../../components/Shell";
import type { CartLine, Till } from "./types";

const LINK = "hit44 font-medium text-primary hover:underline disabled:opacity-50";

export function PlaceLine({ till, scope, disabled, onPick }: { till: Till; scope: string; disabled: boolean; onPick: (id: string) => void }) {
  const [open, setOpen] = useState(false);
  const here = till.location, no = till.not_here, several = till.branches.length > 1;
  if (!no && (!several || scope === here.id)) return null;
  return (
    <div role={no ? "alert" : undefined} className={`flex min-w-0 flex-wrap items-baseline gap-x-2 text-label ${no ? "text-amber-800" : "text-ink-tertiary"}`}>
      <span className="min-w-0">{no && <>{no.closed ? `${no.name} is closed.` : `You can't sell at ${no.name}.`} </>}Selling from {here.name}</span>
      {several && <button type="button" id="sell-from" aria-haspopup="menu" aria-expanded={open} aria-label="Change where you sell from" disabled={disabled} onClick={() => setOpen(!open)} className={LINK}>Change</button>}
      {open && <FloatingMenu anchorSel="#sell-from" label="Selling from" width={220} onClose={() => setOpen(false)}>
        {till.branches.map((b) => <button key={b.id} type="button" role="menuitemradio" aria-checked={b.id === here.id} onClick={() => { setOpen(false); if (b.id !== here.id) onPick(b.id); }}
          className="flex min-h-[34px] w-full items-center gap-2 rounded-md px-2.5 text-left text-sm text-ink-primary hover:bg-slate-50 max-sm:min-h-[44px]"><span className="min-w-0 flex-1 truncate">{b.name}</span>{b.id === here.id && <M n="check" c="text-base text-primary" />}</button>)}
      </FloatingMenu>}
    </div>
  );
}

const many = (n: number, one: string, more: string) => `${n} ${n === 1 ? one : more}`;
/** What is different for this sale since it moved to another branch, in one line. `prices`: how many changed,
    nothing until they are read. */
export function movedText(name: string, lines: CartLine[], prices?: number): string {
  const out = lines.filter((l) => l.stock != null && l.stock <= 0).length, low = lines.filter((l) => l.stock != null && l.stock > 0 && l.qty > l.stock).length;
  const said = [out && `${many(out, "item isn't", "items aren't")} in stock`, low && `${many(low, "item is", "items are")} short`, prices && many(prices, "price changed", "prices changed")].filter(Boolean);
  return said.length ? `${said.join(", ")} at ${name}.` : `Now selling from ${name}.${prices === 0 ? " Everything is in stock, at the same prices." : ""}`;
}
