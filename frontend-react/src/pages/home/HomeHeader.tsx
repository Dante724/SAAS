import { Plus, SlidersHorizontal } from "lucide-react";
import { Link } from "react-router-dom";
import ControlButton from "../../components/ControlButton";
import Tabs from "../../components/Tabs";
import TeklySelect from "../../components/TeklySelect";
import { PERIOD_LABEL } from "./words";
import type { Period, Range } from "./types";

// The thin row on top of Home: + Order and Customize on the left (main button first), the tabs,
// and the one period control on the right. On a phone the tabs take their own line and
// + Order, the period and an icon-only Customize share the next. The branch comes from the
// picker in the top bar. Nothing here appears or moves when the tab changes.
export default function HomeHeader<T extends string>({ tabs, tab, onTab, range, onRange, onOrder, onCustomize, reportsLink }: {
  tabs: { id: T; label: string }[]; tab: T; onTab: (t: T) => void; range: Range; onRange: (r: Range) => void;
  onOrder?: () => void; onCustomize: () => void; /** The same on every tab, so nothing moves when the tab changes. */ reportsLink?: boolean;
}) {
  const date = "glass-input h-[34px] rounded-md px-2 text-sm max-sm:order-5 max-sm:h-11 max-sm:min-w-0 max-sm:flex-1";
  return (
    <div className="flex min-w-0 flex-wrap items-center gap-2 border-b border-hairline max-sm:border-0">
      {onOrder && <ControlButton variant="main" onClick={onOrder} icon={<Plus aria-hidden className="h-4 w-4" />} className="my-1.5 max-sm:order-2 max-sm:my-0 max-sm:h-11 max-sm:flex-1">Order</ControlButton>}
      <ControlButton onClick={onCustomize} icon={<SlidersHorizontal aria-hidden className="h-4 w-4" />} className="my-1.5 max-sm:order-4 max-sm:my-0 max-sm:h-11 max-sm:w-11 max-sm:px-0"><span className="max-sm:sr-only">Customize</span></ControlButton>
      {tabs.length > 1 && <><span aria-hidden className="mx-2 h-5 w-px bg-slate-200 max-sm:hidden" />
        <Tabs label="Home sections" tabs={tabs} value={tab} onChange={onTab} className="self-end !border-b-0 max-sm:order-1 max-sm:w-full max-sm:!border-b" itemClassName="!mb-0 font-medium" /></>}
      <div className="ml-auto flex items-center gap-2 max-sm:contents">
        {reportsLink && <Link to="/reports" className="hit44 mr-2 text-label font-medium text-primary hover:underline max-sm:hidden">See all reports</Link>}
        {range.period === "custom" && <>
          <input type="date" aria-label="From" value={range.from || ""} max={range.to || undefined} onChange={(e) => onRange({ ...range, from: e.target.value })} className={date} />
          <input type="date" aria-label="To" value={range.to || ""} min={range.from || undefined} onChange={(e) => onRange({ ...range, to: e.target.value })} className={date} />
        </>}
        <TeklySelect aria-label="Period" value={range.period} onChange={(e) => onRange({ ...range, period: e.target.value as Period })}
          className="h-[34px] rounded-md bg-white pl-3 pr-8 text-sm font-medium text-ink-primary shadow-control max-sm:order-3 max-sm:h-11 max-sm:min-w-0 max-sm:flex-1">
          {(Object.keys(PERIOD_LABEL) as Period[]).map((p) => <option key={p} value={p}>{PERIOD_LABEL[p]}</option>)}
        </TeklySelect>
      </div>
    </div>
  );
}
