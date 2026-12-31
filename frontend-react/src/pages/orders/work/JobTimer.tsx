import { useEffect, useState } from "react";
import { api } from "../../../api/client";
import ControlButton from "../../../components/ControlButton";
import FloatingMenu from "../../../components/FloatingMenu";
import { M } from "../../../components/Shell";
import { itemName, type JobItem } from "../jobItems";
import { clockText, minutesText, secondsOf, useHandOver, useSince, type OnLine } from "./clock";
import { hoursText, type Line } from "./line";

const ROW = "flex w-full items-baseline gap-4 rounded-md px-2.5 py-2 text-left text-sm font-medium text-ink-primary hover:bg-slate-50 focus-visible:bg-slate-50 max-sm:min-h-11 max-sm:items-center";

/** The job's timer in its header: this person's own time. With more than one line of work it first
 *  asks which one, so the time lands where it was spent. */
export default function JobTimer({ orderId, people, at, me, lines, busy, onStart, onStop }: {
  orderId: string; people: OnLine[]; at: number; me?: string; /** The work that can be timed. */ lines: Line[]; busy?: boolean;
  onStart: (line?: Line) => Promise<void>; onStop: (entryIds: string[]) => Promise<void>;
}) {
  const [asking, setAsking] = useState(false);
  const [items, setItems] = useState<JobItem[]>([]);
  const mine = people.filter((p) => p.employee_id === me);
  const on = mine.filter((p) => p.running);
  const sec = secondsOf(mine, useSince(on.length > 0, at));
  // Two items on one job can need the same work: then each choice also says which item it is for.
  const tagged = lines.some((l) => l.order_item_id);
  useEffect(() => {
    if (asking && tagged) api.get<{ items?: JobItem[] }>(`/orders/${orderId}/items`).then((r) => setItems(r.items || [])).catch(() => { /* silent: the names stand on their own */ });
  }, [asking, tagged, orderId]);
  const { box, acted } = useHandOver(on.length ? "on" : "off");
  const start = (line?: Line) => { setAsking(false); acted(); void onStart(line); };

  if (on.length) return <div ref={box}>
    <ControlButton className="max-sm:h-11" disabled={busy} onClick={() => { acted(); void onStop(on.flatMap((p) => p.entry_ids)); }} title="Stop your timer"
      aria-label={`Stop your timer, ${minutesText(sec)}`} icon={<span className="h-[7px] w-[7px] rounded-full bg-emerald-600" />}>
      <span className="tabular-nums text-emerald-700">{clockText(sec)}</span><M n="stop" c="text-base text-ink-tertiary" />
    </ControlButton>
  </div>;
  return <div ref={box}>
    <ControlButton data-job-timer className="max-sm:h-11" disabled={busy} title="Start your timer" icon={<M n="play_arrow" c="text-base text-ink-tertiary" />}
      aria-haspopup={lines.length > 1 ? "menu" : undefined} aria-expanded={lines.length > 1 ? asking : undefined}
      onClick={() => { if (lines.length > 1) setAsking((v) => !v); else start(lines[0]); }}>
      Timer{sec >= 60 && <span className="font-normal tabular-nums text-ink-tertiary max-sm:hidden">{minutesText(sec)}</span>}
    </ControlButton>
    {asking && (
      <FloatingMenu anchorSel="[data-job-timer]" align="end" width={350} label="What are you working on?" onClose={() => setAsking(false)}>
        <div aria-hidden="true" className="px-2.5 pb-1.5 pt-2 text-label text-ink-tertiary">What are you working on?</div>
        {lines.map((l) => {
          const item = items.length > 1 && items.find((it) => it.id === l.order_item_id);
          return (
            <button key={l.id} type="button" role="menuitem" className={ROW} onClick={() => start(l)}>
              <span className="min-w-0 flex-1 break-words">{l.description || "Work"}{item && <span className="block text-label font-normal text-ink-tertiary">{itemName(item)}</span>}</span>
              {Number(l.booked_hours) > 0 && <span className="shrink-0 text-label font-normal text-ink-tertiary">{hoursText(Number(l.booked_hours))} booked</span>}
            </button>
          );
        })}
        <div role="separator" className="my-1.5 border-t border-hairline" />
        <button type="button" role="menuitem" className={ROW} onClick={() => start()}>The whole job</button>
      </FloatingMenu>
    )}
  </div>;
}

/** Everyone's time on the job, counting on while someone works. */
export function TimeSoFar({ total, people, at }: { total: number; people: OnLine[]; at: number }) {
  const on = people.filter((p) => p.running);
  const since = useSince(on.length > 0, at);
  return <span className="text-lg font-semibold tabular-nums">{minutesText(total + secondsOf(on, since) - secondsOf(on, 0))}</span>;
}
