import { useEffect, useState, type ReactNode } from "react";
import { M } from "../../../components/Shell";
import ControlButton from "../../../components/ControlButton";
import { api } from "../../../api/client";
import { useAssets } from "../../../hooks/useAssets";
import { itemName, itemNumber, type ItemMatch } from "../../../components/ItemNumberBox";
import type { Draft } from "../../../components/CustomerBox";
import { useTerminology } from "../../../lib/useTerminology";
import { dayDate, fmtDay, serverDate } from "../../../lib/serverTime";
import { money } from "../types";

// What to know about the customer while booking them in: warranty still running, anything to watch
// out for, the devices they own and what was done before. The create form shows it on the right.
export type Warranty = { order_id: string; order_number: string; until: string; device_id?: string | null; item?: string | null; what?: string | null };
export type History = {
  id: string; name: string; since?: string | null; jobs: number; watch_out?: string | null; balance: number | null;
  warranties: Warranty[];
  past_jobs: { id: string; order_number: string; status?: string; what?: string | null; item?: string | null; total: number | null; created_at?: string | null }[];
};
export type Known = { state: "none" | "loading" | "ready" | "error"; history: History | null; items: ItemMatch[]; retry: () => void };

export function useCustomerHistory(clientId: string | null): Known {
  const assets = useAssets();
  const [got, setGot] = useState<{ id: string; history: History | null; items: ItemMatch[]; failed?: boolean } | null>(null);
  const [again, setAgain] = useState(0);
  useEffect(() => {
    if (!clientId) { setGot(null); return; }
    let live = true;
    setGot(null);
    Promise.all([
      api.get<History>(`/clients/${clientId}/job-history`),
      // Their devices are a help, not a must: without them the rest of the panel still shows.
      !assets ? [] : api.get<{ items: ItemMatch[] }>(`/assets/lookup?client_id=${encodeURIComponent(clientId)}`).then((r) => r.items || []).catch(() => [] as ItemMatch[]),
    ]).then(([history, items]) => {
      if (!live) return;
      if (!Array.isArray(history?.past_jobs)) throw new Error("no history");      // an answer we can't read shows "Couldn't load", never a broken form
      setGot({ id: clientId, history, items: items.filter((m) => m.client?.id === clientId) });
    })
      .catch(() => { if (live) setGot({ id: clientId, history: null, items: [], failed: true }); });
    return () => { live = false; };
  }, [clientId, again, assets]);
  const mine = got && got.id === clientId ? got : null;
  return {
    state: !clientId ? "none" : !mine ? "loading" : mine.failed ? "error" : "ready",
    history: mine?.history || null, items: mine?.items || [], retry: () => setAgain((n) => n + 1),
  };
}

const pastJobs = (n: number) => (n === 1 ? "1 past job" : n ? `${n} past jobs` : "No past jobs");
const since = (iso?: string | null) => { const d = serverDate(iso); return d ? `Since ${d.toLocaleDateString(undefined, { month: "short", year: "numeric" })}` : ""; };

/** The warranty that matters most: the one on the item being booked in, else the one that runs longest. */
export function mainWarranty(h: History | null, deviceId?: string | null): Warranty | null {
  const all = h?.warranties || [];
  return all.find((w) => deviceId && w.device_id === deviceId) || all[0] || null;
}
const covered = (w: Warranty, deviceId?: string | null) =>
  `${w.what || "Earlier work"}${w.device_id && w.device_id === deviceId ? " on this item" : w.item ? ` on ${w.item}` : ""}, ${w.order_number}.`;

const Head = ({ children }: { children: ReactNode }) => <h4 className="border-b border-hairline pb-2.5 text-sm font-semibold leading-5 text-ink-primary">{children}</h4>;

type BodyProps = { known: Known; draft: Draft | null; deviceId: string | null; /** every item already on this job */ used?: string[]; onUse?: (m: ItemMatch) => void };

function Body({ known, draft, deviceId, used, onUse }: BodyProps) {
  const assets = useAssets();
  const term = useTerminology(), things = term.form ? term.assets.toLowerCase() : "devices";
  const text = "pt-5 text-sm leading-[22px] text-ink-secondary";
  if (known.state === "loading") return (
    <div role="status" aria-label="Loading customer history" className="flex flex-col gap-3 pt-5">
      {[3, 5, 4, 5].map((w, i) => <span key={i} className="sk block h-3.5" style={{ width: `${w * 18}%` }} />)}
    </div>
  );
  if (known.state === "error") return (
    <div className="pt-5"><p role="status" className="text-sm leading-[22px] text-ink-secondary">Couldn't load this customer's history. You can still create the job.</p>
      <ControlButton className="mt-3" onClick={known.retry}>Try again</ControlButton></div>
  );
  const h = known.history;
  if (!h) {
    const first = draft?.name.trim().split(/\s+/)[0];
    const typed = (draft?.phone || "").replace(/\D/g, "").length >= 6;
    return <p className={text}>{!draft ? `Choose a customer and you'll see their ${assets ? `${things}, ` : ""}past jobs, warranty and anything to watch out for.`
      : draft.taken ? "Someone in Contacts already has this phone number. Use that customer to see their history."
      : `${typed ? "No one else has this phone number. " : ""}${first ? `${first}'s` : "Their"} ${assets ? `${things} and jobs` : "jobs"} will be listed here next time.`}</p>;
  }
  const w = mainWarranty(h, deviceId);
  return <>
    {w && (
      <div className="border-b border-hairline py-5">
        <p className="text-label font-semibold text-primary">Under warranty</p>
        <p className="mt-1 text-xl font-medium leading-[26px] tracking-tight text-ink-primary">Until {fmtDay(w.until)}</p>
        <p className="mt-1.5 text-label text-ink-secondary">{covered(w, deviceId)} Check whether today's fault is covered.</p>
      </div>
    )}
    {h.watch_out && (
      <div className="border-b border-hairline py-5">
        <p className="text-label font-semibold text-ink-secondary">Watch out</p>
        <p className="mt-0.5 whitespace-pre-line break-words text-md text-ink-primary">{h.watch_out}</p>
      </div>
    )}
    {known.items.length > 0 && (
      <div className="pt-5">
        <Head>Their {things}</Head>
        <ul className="flex flex-col gap-4 pt-4">
          {known.items.map((m) => (
            <li key={m.id} className="flex items-start justify-between gap-3">
              <div className="min-w-0"><p className="break-words text-md font-medium text-ink-primary">{itemName(m)}</p>
                <p className="truncate text-label text-ink-tertiary">{itemNumber(m) || "No number"}</p></div>
              {m.id === deviceId || used?.includes(m.id) ? <span className="mt-1.5 shrink-0 text-label font-medium text-ink-tertiary">On this job</span>
                : onUse && <ControlButton aria-label={`Use ${itemName(m)} ${itemNumber(m)}`.trim()} onClick={() => onUse(m)}>Use</ControlButton>}
            </li>
          ))}
        </ul>
      </div>
    )}
    {h.past_jobs.length > 0 ? (
      <div className={known.items.length ? "pt-7" : "pt-5"}>
        <Head>Past jobs</Head>
        <ul className="flex flex-col gap-4 pt-4">
          {h.past_jobs.map((j) => {
            const d = serverDate(j.created_at);
            return (
              <li key={j.id} className="grid grid-cols-[54px_minmax(0,1fr)] gap-x-3.5">
                <span className="whitespace-nowrap text-right text-xs leading-5 tabular-nums text-ink-tertiary">
                  {d?.toLocaleDateString(undefined, { month: "short", day: "numeric" })}<br />{d?.getFullYear()}</span>
                <span className="min-w-0"><span className="block break-words text-md text-ink-primary">{j.what || j.order_number}</span>
                  <span className="block text-label text-ink-tertiary">{[j.item, j.total != null ? money(j.total) : ""].filter(Boolean).join(", ")}</span></span>
              </li>
            );
          })}
        </ul>
      </div>
    ) : !w && !h.watch_out && !known.items.length && <p className={text}>Nothing on file yet. This is their first job here.</p>}
  </>;
}

const title = (known: Known, draft: Draft | null, name?: string) => known.history?.name || name || draft?.name.trim() || "Customer history";

/** The panel on the right of the form. Folds to a thin strip and stays that way until opened. */
export function HistoryPanel({ name, folded, onFold, ...p }: BodyProps & { name?: string; folded: boolean; onFold: (f: boolean) => void }) {
  const h = p.known.history;
  const heading = title(p.known, p.draft, name);
  if (folded) return (
    <aside aria-label="Customer history" className="hidden w-12 shrink-0 flex-col items-center border-l border-hairline pt-5 lg:flex">
      <button type="button" aria-label="Show customer history" title="Show customer history" aria-expanded={false} onClick={() => onFold(false)}
        className="hit44 grid h-8 w-8 place-items-center rounded-md text-ink-tertiary hover:bg-slate-100 hover:text-ink-primary"><M n="chevron_left" c="text-xl" /></button>
      <span className="mt-5 max-h-[60vh] truncate text-sm font-semibold text-ink-primary [writing-mode:vertical-rl]">{heading}</span>
    </aside>
  );
  return (
    <aside aria-label="Customer history" className="hidden w-[340px] shrink-0 flex-col overflow-y-auto border-l border-hairline px-6 pb-8 lg:flex">
      <div className="mt-5 flex h-8 shrink-0 items-center justify-between gap-3">
        <h3 className="truncate text-base font-semibold text-ink-primary">{heading}</h3>
        <button type="button" aria-label="Hide customer history" title="Hide" aria-expanded onClick={() => onFold(true)}
          className="hit44 -mr-1.5 grid h-8 w-8 shrink-0 place-items-center rounded-md text-ink-tertiary hover:bg-slate-100 hover:text-ink-primary"><M n="chevron_right" c="text-xl" /></button>
      </div>
      {/* 33px below, so this line sits level with the one under the form's tabs. */}
      <div className="mt-5 flex shrink-0 justify-between gap-3 border-b border-hairline pb-8 text-label text-ink-tertiary">
        {h ? <><span>{pastJobs(h.jobs)}</span><span>{since(h.since)}</span></> : <span>{p.draft ? "Not in Contacts yet" : name ? "\u00a0" : "Nobody chosen yet"}</span>}
      </div>
      <Body {...p} />
    </aside>
  );
}

/** The same in one or two lines under the customer, where there is no room for the panel. */
export function HistorySummary({ known, deviceId, always, onOpen }: { known: Known; deviceId: string | null; always: boolean; onOpen: () => void }) {
  const h = known.history;
  if (!h) return null;
  const w = mainWarranty(h, deviceId);
  if (!w && !h.watch_out && !h.jobs) return null;
  const days = w ? dayDate(w.until) : null;
  return (
    <div className={`mt-3 flex items-start justify-between gap-3 text-label ${always ? "" : "lg:hidden"}`}>
      <div className="min-w-0">
        {w && days && <><p className="font-semibold text-primary">Under warranty until {fmtDay(w.until)}</p>
          <p className="text-ink-secondary">{covered(w, deviceId)}</p></>}
        {h.watch_out && <p className="break-words text-ink-secondary"><span className="font-semibold">Watch out:</span> {h.watch_out}</p>}
      </div>
      {h.jobs > 0 && <button type="button" onClick={onOpen} className="hit44 shrink-0 whitespace-nowrap rounded font-medium text-primary hover:underline">{pastJobs(h.jobs)}</button>}
    </div>
  );
}

export { Body as HistoryBody };
