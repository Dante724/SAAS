// Sales: the counter, where a sale is rung up, and every sale made.
import { useCallback, useRef, useState } from "react";
import { useSearchParams } from "react-router-dom";
import Shell from "../../components/Shell";
import Tabs from "../../components/Tabs";
import { useMe } from "../../context/Me";
import { useCardReaders } from "../../lib/cardReaders";
import Counter from "./Counter";
import RecentSales from "./RecentSales";

export { default as ReturnSheet } from "./ReturnSheet";
export { stockChip } from "./types";

type Tab = "counter" | "recent";

export default function SalesPOS() {
  const { can } = useMe();
  // A link can open a sale or the list for some days (/sales?tab=recent&from=&to=, /sales?sale=ID).
  const [sp, setSp] = useSearchParams();
  const tab: Tab = sp.get("tab") === "recent" || sp.get("sale") ? "recent" : "counter";
  const go = (t: Tab, more: Record<string, string> = {}) => setSp(t === "counter" ? {} : { tab: "recent", ...more });
  const [toast, setToast] = useState<string | null>(null);
  const timer = useRef<ReturnType<typeof setTimeout>>();
  const flash = useCallback((m: string) => { setToast(m); clearTimeout(timer.current); timer.current = setTimeout(() => setToast(null), 3200); }, []);
  // Card readers switched off on the server: no "Charge on reader", no reader payments list.
  const readerOk = useCardReaders() && can("can_take_card_payments") && can("can_take_payments");
  return (
    <Shell title="Sales">
      <Tabs label="Sales sections" className="flex-shrink-0 !border-hairline px-6 pt-3 max-sm:px-4" value={tab} onChange={(t) => go(t)}
        tabs={[{ id: "counter" as Tab, label: "Counter" }, { id: "recent" as Tab, label: "Recent sales" }]} />
      {tab === "counter"
        ? <Counter onFlash={flash} readerOk={readerOk} onOpenSale={(id) => go("recent", { sale: id })} onToday={(day) => go("recent", { from: day, to: day })} />
        : <div className="flex-1 overflow-y-auto p-6 max-sm:p-4"><RecentSales onNew={() => go("counter")} onFlash={flash} readerOk={readerOk} /></div>}
      {toast && <div role="status" className="fixed bottom-6 left-1/2 z-[90] max-w-[calc(100vw-32px)] -translate-x-1/2 rounded-md bg-ink-primary px-4 py-2.5 text-sm font-medium text-white shadow-clay-drawer">{toast}</div>}
    </Shell>
  );
}
