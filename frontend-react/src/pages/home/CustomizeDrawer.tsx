import { useState } from "react";
import { ChevronDown, ChevronUp, GripVertical } from "lucide-react";
import Drawer from "../../components/Drawer";
import ControlButton from "../../components/ControlButton";
import Switch from "../../components/Switch";
import TeklySelect from "../../components/TeklySelect";
import { IconButton } from "../../components/Button";
import { api } from "../../api/client";
import { currencySymbol } from "../orders/types";
import { parseMoneyInput } from "../../lib/moneyInput";
import { getLocale } from "../../i18n";
import { BLOCKS, isShown, moveBlock, ordered, setShown, type BlockDef, type Layout } from "./layout";
import { PERIOD_LABEL } from "./words";
import type { Period, TabId } from "./types";

/** Someone who sees only their own jobs has one tab, Overview; for everyone else "mine" is its own tab. */
const nameOf = (t: string, alone: boolean) => (t === "mine" && !alone ? "My numbers" : TAB_LABEL[t]);
export const TAB_LABEL: Record<string, string> = { overview: "Overview", business: "Business", team: "Team", mine: "Overview" };

// Customize Home: switch blocks on and off and put them in your order (drag, or the arrows for a
// keyboard), choose what Home opens on. Only your own Home changes. The monthly target is the
// shop's, so only the owner gets that field.
export default function CustomizeDrawer({ layout, tabs, allowed, owner, target, onSave, onClose, onTargetSaved }: {
  layout: Layout; tabs: (TabId | "mine")[]; /** Blocks this person's rights allow. */ allowed: (id: string) => boolean; owner: boolean; target: number | null | undefined;
  onSave: (l: Layout) => Promise<void>; onClose: () => void; onTargetSaved: () => void;
}) {
  const tabLabel = (t: string) => nameOf(t, tabs.length === 1);
  const [l, setL] = useState<Layout>(layout);
  const [amount, setAmount] = useState(target != null ? String(target) : "");
  const [editing, setEditing] = useState(false);
  // Separators while it is only being read (1,300,000); the plain number while typing.
  const shownAmount = editing || amount.trim() === "" || parseMoneyInput(amount) == null ? amount : parseMoneyInput(amount)!.toLocaleString(getLocale(), { maximumFractionDigits: 2 });
  const [busy, setBusy] = useState(false), [err, setErr] = useState(""), [drag, setDrag] = useState<string | null>(null);
  const save = async () => {
    setBusy(true); setErr("");
    try {
      if (owner) {
        const n = amount.trim() === "" ? null : parseMoneyInput(amount);
        if (amount.trim() !== "" && (n == null || n < 0)) { setErr("The monthly target needs to be an amount, like 1300000."); setBusy(false); return; }
        if ((n ?? null) !== (target ?? null)) { await api.put("/home/target", { amount: n }); onTargetSaved(); }
      }
      await onSave(l); onClose();
    } catch (e: any) { setErr(`Your changes didn't save. ${e?.message || "Check your connection and try again."}`); }
    finally { setBusy(false); }
  };
  const row = (b: BlockDef, i: number, list: BlockDef[]) => (
    <li key={b.id} draggable onDragStart={() => setDrag(b.id)} onDragEnd={() => setDrag(null)} onDragOver={(e) => { if (drag && drag !== b.id) e.preventDefault(); }}
      onDrop={(e) => { e.preventDefault(); if (drag) setL(moveBlock(l, drag, b.id)); setDrag(null); }}
      className={`flex min-h-[40px] items-center gap-1.5 border-b border-hairline text-sm max-sm:min-h-[48px] ${drag === b.id ? "opacity-50" : ""}`}>
      <GripVertical aria-hidden className="h-4 w-4 shrink-0 cursor-grab text-ink-tertiary" />
      <span className="min-w-0 flex-1 truncate text-ink-primary">{b.label}{b.always && <span className="ml-2 text-xs text-ink-tertiary">always shown</span>}</span>
      <IconButton label={`Move ${b.label} up`} disabled={i === 0} onClick={() => setL(moveBlock(l, b.id, list[i - 1].id))} icon={<ChevronUp className="h-4 w-4" />} />
      <IconButton label={`Move ${b.label} down`} disabled={i === list.length - 1} onClick={() => setL(moveBlock(l, b.id, list[i + 1].id))} icon={<ChevronDown className="h-4 w-4" />} />
      <Switch size="sm" on={isShown(l, b.id)} disabled={!!b.always} onChange={(v) => setL(setShown(l, b.id, v))} label={`Show ${b.label}`} />
    </li>
  );
  const sel = "h-[34px] w-full rounded-md bg-white px-2.5 text-sm shadow-control max-sm:h-11";
  return (
    <Drawer title="Customize Home" sub="Changes only your own Home." label="Customize Home" onClose={onClose} size="sm"
      footer={<><ControlButton variant="main" busy={busy} onClick={save} className="max-sm:h-11">Save</ControlButton><ControlButton onClick={onClose} className="max-sm:h-11">Cancel</ControlButton>
        <button type="button" onClick={() => setL({ v: 1, snooze: l.snooze })} className="hit44 ml-auto text-label font-medium text-primary hover:underline">Back to the default</button></>}>
      {err && <p role="alert" className="mb-3 text-sm text-rose-700">{err}</p>}
      {tabs.map((t) => {
        const main = ordered(l, t).filter((b) => allowed(b.id) && !b.extra), extra = ordered(l, t).filter((b) => allowed(b.id) && b.extra);
        if (!main.length && !extra.length) return null;
        return (
          <div key={t} className="mb-4">
            <h4 className="pb-1 text-label font-medium text-ink-tertiary">{tabLabel(t)}</h4>
            <ul aria-label={`${tabLabel(t)} blocks`} className="border-t border-hairline">{main.map((b, i) => row(b, i, main))}</ul>
            {t === "overview" && owner && allowed("chart") && (
              <label className="flex min-h-[44px] items-center gap-3 border-b border-hairline text-sm">
                <span className="min-w-0 flex-1 pl-[22px] text-ink-primary">Monthly target<span className="ml-2 text-xs text-ink-tertiary">for the whole shop</span></span>
                <span className="text-ink-tertiary">{currencySymbol()}</span>
                <input inputMode="decimal" value={shownAmount} onFocus={() => setEditing(true)} onBlur={() => setEditing(false)} onChange={(e) => setAmount(e.target.value)} placeholder="None" aria-label="Monthly target" className="glass-input h-[34px] w-32 rounded-md px-2.5 text-right text-sm tabular-nums max-sm:h-11" />
              </label>
            )}
            {extra.length > 0 && <><h5 className="pb-1 pt-3 text-xs text-ink-tertiary">More, off until you switch them on</h5><ul aria-label={`More ${tabLabel(t)} blocks`} className="border-t border-hairline">{extra.map((b, i) => row(b, i, extra))}</ul></>}
          </div>
        );
      })}
      <h4 className="pb-2 text-label font-medium text-ink-tertiary">Home opens on</h4>
      <div className="grid grid-cols-2 gap-3">
        <label className="text-xs text-ink-tertiary">Tab<TeklySelect value={l.tab && tabs.includes(l.tab) ? l.tab : tabs[0]} onChange={(e) => setL({ ...l, tab: e.target.value as Layout["tab"] })} className={`${sel} mt-1`}>{tabs.map((t) => <option key={t} value={t}>{tabLabel(t)}</option>)}</TeklySelect></label>
        <label className="text-xs text-ink-tertiary">Period<TeklySelect value={l.period || "month"} onChange={(e) => setL({ ...l, period: e.target.value as Period })} className={`${sel} mt-1`}>{(["today", "7d", "30d", "month"] as Period[]).map((p) => <option key={p} value={p}>{PERIOD_LABEL[p]}</option>)}</TeklySelect></label>
      </div>
    </Drawer>
  );
}
export { BLOCKS };
