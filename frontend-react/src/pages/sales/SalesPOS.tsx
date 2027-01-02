// Sales: the counter, where a sale is rung up, and every sale made.
import { useCallback, useRef, useState } from "react";
import { useSearchParams } from "react-router-dom";
import Shell from "../../components/Shell";
import Tabs from "../../components/Tabs";
import { useMe } from "../../context/Me";
import { useCardReaders } from "../../lib/cardReaders";
import Counter from "./Counter";
import RecentSales from "./RecentSales";
import { cash, type Till } from "./types";

export { default as ReturnSheet } from "./ReturnSheet";
export { stockChip } from "./types";

type Tab = "counter" | "recent";

export default function SalesPOS() {
  const { can, me } = useMe();
  // A link can open a sale or the list for some days (/sales?tab=recent&from=&to=, /sales?sale=ID).
  const [sp, setSp] = useSearchParams();
  const tab: Tab = sp.get("tab") === "recent" || sp.get("sale") ? "recent" : "counter";
  const go = (t: Tab, more: Record<string, string> = {}) => setSp(t === "counter" ? {} : { tab: "recent", ...more });
  const who = me?.id || "";                                  // another person on this device: a counter of their own
  const [till, setTill] = useState<{ who: string; till: Till } | null>(null);
  const onTill = useCallback((t: Till) => setTill({ who, till: t }), [who]);
  const today = tab === "counter" && till?.who === who ? till.till.today : null;      // only for those who may see it
  const [toast, setToast] = useState<string | null>(null);
  const timer = useRef<ReturnType<typeof setTimeout>>();
  const flash = useCallback((m: string) => { setToast(m); clearTimeout(timer.current); timer.current = setTimeout(() => setToast(null), 3200); }, []);
  // Card readers switched off on the server: no "Charge on reader", no reader payments list.
  const readerOk = useCardReaders() && can("can_take_card_payments") && can("can_take_payments");
  return (
    <Shell title="Sales">
      <div className="relative flex-shrink-0">
        <Tabs label="Sales sections" className="!border-hairline px-6 pt-3 max-sm:px-4" value={tab} onChange={(t) => go(t)}
          tabs={[{ id: "counter" as Tab, label: "Counter" }, { id: "recent" as Tab, label: "Recent sales" }]} />
        {today && <span className="absolute right-6 top-6 text-sm max-sm:right-4"><button type="button" onClick={() => go("recent", { from: today.date, to: today.date })} className="hit44 text-sm text-ink-secondary hover:text-primary">
          <span className="max-sm:hidden">Sold today </span><span className="font-medium tabular-nums text-ink-primary">{cash(today.amount)}</span><span className="sm:hidden"> today</span><span className="max-sm:hidden"> in {today.count} {today.count === 1 ? "sale" : "sales"}</span></button></span>}
      </div>
      {tab === "counter"
        ? <Counter key={who} onFlash={flash} readerOk={readerOk} onOpenSale={(id) => go("recent", { sale: id })} onTill={onTill} />
        : <div className="flex-1 overflow-y-auto p-6 max-sm:p-4"><RecentSales onNew={() => go("counter")} onFlash={flash} readerOk={readerOk} /></div>}
      {toast && <div role="status" className="pointer-events-none fixed bottom-20 left-1/2 z-[90] max-w-[calc(100vw-32px)] -translate-x-1/2 rounded-md bg-ink-primary px-4 py-2.5 text-sm font-medium text-white shadow-clay-drawer">{toast}</div>}
    </Shell>
  );
}
