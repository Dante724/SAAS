import { createContext, useContext, useState } from "react";
import { Link } from "react-router-dom";
import { ChevronRight } from "lucide-react";
import Drawer from "../../components/Drawer";
import { M } from "../../components/Shell";
import { useMe } from "../../context/Me";
import { BlockFailed, Card, Sk } from "./parts";
import { mayOpen } from "./links";
import { isSnoozed, type Layout, type SnoozeHow } from "./layout";
import { plural } from "./words";
import type { Load } from "./useLoad";
import type { Feed, FeedItem } from "./types";

// The action per signal: the button takes you straight to where you finish it.
const ACTION: Record<string, { label: string; icon: string }> = {
  overdue: { label: "Reassign", icon: "group_add" }, messages: { label: "Reply", icon: "open_in_new" }, ready: { label: "Notify", icon: "notifications" },
  urgent: { label: "Review", icon: "chevron_right" }, unpaid: { label: "Remind", icon: "open_in_new" }, lowstock: { label: "Reorder", icon: "point_of_sale" },
  tasks: { label: "Open", icon: "open_in_new" }, inquiries: { label: "Triage", icon: "open_in_new" },
};
const TONE: Record<string, string> = {
  danger: "bg-rose-50 text-rose-700 border-rose-200", warning: "bg-amber-50 text-amber-800 border-amber-200",
  success: "bg-emerald-50 text-emerald-700 border-emerald-200", info: "bg-blue-50 text-primary border-blue-200",
};
const KIND: Record<string, string> = { overdue: "Late jobs", messages: "Customer messages", ready: "Ready for pickup", urgent: "Urgent jobs", unpaid: "Unpaid invoices", lowstock: "Low stock", tasks: "Tasks", inquiries: "Inquiries" };
export const TOP = 3;
const gone = (l: Layout) => Object.values(l.snooze || {}).some((s) => "never" in s);
/** What this person just did to a row here (put away or brought back), with the number it had then. */
export type Moved = Record<string, { away: boolean; count: number; until?: string }>;
// The server marks the rows this person put away (`snoozed`); an older server doesn't, and then the
// saved layout decides. A change just saved here wins over an answer that doesn't know it yet, so
// Snooze and Bring back show at once; a snoozed row still comes back when its number grows.
const away = (layout: Layout, it: FeedItem, moved: Moved = {}, now = Date.now()) => {
  const m = moved[it.key];
  if (m && !(m.away && (it.count > m.count || (m.until != null && Date.parse(m.until) <= now)))) return m.away;
  return it.snoozed ?? isSnoozed(layout, it, now);
};
export const visibleItems = (feed: Feed | null, layout: Layout, moved: Moved = {}, now = Date.now()) => (feed?.items || []).filter((it) => !away(layout, it, moved, now));
export type SnoozeActs = { moved: Moved; onSnooze: (it: FeedItem, how: SnoozeHow) => Promise<void>; onBack: (key: string) => Promise<void> };

/** True for someone who sees only their own jobs: they open a late job, they don't hand it to someone else. */
export const OwnJobs = createContext(false);
function Row({ it, children }: { it: FeedItem; children?: React.ReactNode }) {
  const { me, can } = useMe(), ownOnly = useContext(OwnJobs);
  // Someone who can't hand a job to another person gets "Open", not "Reassign".
  const a = (it.key === "overdue" && (ownOnly || !can("can_assign_staff")) ? { label: "Open", icon: "open_in_new" } : ACTION[it.key]) || { label: "Review", icon: "chevron_right" }, tone = TONE[it.kind] || TONE.info, open = mayOpen(me, can, it.to);
  return (
    <li className="flex min-h-[50px] items-center gap-3 rounded-md border border-hairline px-2.5 py-1.5 max-sm:min-h-[56px]">
      <span aria-hidden className={`flex h-[30px] w-[30px] shrink-0 items-center justify-center rounded-md border ${tone}`}><M n={it.icon} c="text-base" /></span>
      <span className="line-clamp-2 min-w-0 flex-1 text-sm font-medium leading-[18px] text-ink-primary" title={it.title}>{it.title}</span>
      {open && <Link to={it.to} aria-label={`${a.label}: ${it.title}`} className={`hit44 inline-flex h-[34px] shrink-0 items-center gap-1.5 rounded-md border px-2.5 text-label font-medium hover:brightness-95 max-sm:h-11 ${tone}`}><M n={a.icon} c="text-sm" />{a.label}</Link>}
      {children}
    </li>
  );
}

export type Extra = { key: "watchdog" | "drafts"; count: number };

// Needs you: the three things most worth doing now. The rest, and snoozing, is behind "See all".
// Watchdog and messages waiting for an OK are two plain rows at the foot of the same card.
export default function NeedsYou({ load, layout, acts, extras, onExtra, fill }: {
  load: Load<Feed>; layout: Layout; acts: SnoozeActs; extras: Extra[]; onExtra: (k: Extra["key"]) => void; fill?: boolean;
}) {
  const [all, setAll] = useState(false);
  const items = visibleItems(load.data, layout, acts.moved);
  return (
    <>
    <Card label="Needs you" className={`flex flex-col ${fill ? "h-full" : ""}`}>
      <h3 className="px-[18px] pb-2.5 pt-3.5 text-base font-semibold text-ink-primary">Needs you</h3>
      {load.error ? <BlockFailed what="Needs you" onRetry={load.reload} />
        : !load.data ? <ul aria-busy="true" className="grid gap-1.5 px-3.5 pb-3">{[0, 1, 2].map((i) => <li key={i} className="flex h-[50px] items-center gap-3 rounded-md border border-hairline px-2.5 max-sm:h-[56px]"><Sk className="h-[30px] w-[30px]" /><Sk className="h-3.5 w-40 max-w-[50%]" /></li>)}</ul>
        : items.length === 0 ? <p className="px-[18px] pb-4 text-sm text-ink-secondary">{load.data.items.length ? "Everything here is snoozed." : "Nothing needs you right now."}{load.data.items.length > 0 && <button type="button" onClick={() => setAll(true)} className="hit44 ml-2 text-label font-medium text-primary hover:underline">See all</button>}</p>
        : <>
          <ul className="flex flex-col gap-1.5 px-3.5">{items.slice(0, TOP).map((it) => <Row key={it.key} it={it} />)}</ul>
          {(items.length > TOP || load.data.items.length > items.length || gone(layout)) ? <div className="px-[18px] pb-3 pt-2.5"><button type="button" onClick={() => setAll(true)} className="hit44 text-label font-medium text-primary hover:underline">{items.length > TOP ? `See all ${items.length}` : "Snoozed"}</button></div> : <div className="pb-3" />}
        </>}
      {extras.length > 0 && (
        <div className="mt-auto">
          {extras.map((e) => (
            <button key={e.key} type="button" onClick={() => onExtra(e.key)} className="flex h-11 w-full items-center gap-2.5 border-t border-hairline px-[18px] text-left text-sm hover:bg-slate-50 max-sm:h-12">
              {e.key === "watchdog" ? <span aria-hidden className="mx-[3px] h-2 w-2 shrink-0 rounded-full bg-amber-500" /> : <M n="send" c="text-base text-primary" />}
              <span className="font-medium text-ink-primary">{e.key === "watchdog" ? "Watchdog" : plural(e.count, "message")}</span>
              <span className="truncate text-ink-secondary">{e.key === "watchdog" ? `${plural(e.count, "thing")} to check` : "waiting for your OK"}</span>
              <ChevronRight aria-hidden className="ml-auto h-4 w-4 shrink-0 text-ink-tertiary" />
            </button>
          ))}
        </div>
      )}
    </Card>
    {all && load.data && <NeedsPanel feed={load.data} layout={layout} acts={acts} onClose={() => setAll(false)} />}
    </>
  );
}

/** Everything that needs you, with snooze: until tomorrow, for a week, or never for this kind; and a way back. */
export function NeedsPanel({ feed, layout, acts, onClose }: { feed: Feed; layout: Layout; acts: SnoozeActs; onClose: () => void }) {
  const [menu, setMenu] = useState<string | null>(null);
  const [err, setErr] = useState("");
  const shown = feed.items.filter((it) => !away(layout, it, acts.moved)), snoozed = feed.items.filter((it) => away(layout, it, acts.moved));
  // Kinds hidden for good may not be in today's list at all: they are listed by name so they can come back.
  const gone = Object.entries(layout.snooze || {}).filter(([k, s]) => "never" in s && !feed.items.some((it) => it.key === k)).map(([k]) => k);
  const save = (doing: Promise<void>) => { setMenu(null); setErr(""); doing.catch(() => setErr("That didn't save. Check your connection and try again.")); };
  return (
    <Drawer title="Needs you" sub={shown.length ? `${plural(shown.length, "thing")} to do` : undefined} label="Everything that needs you" onClose={onClose} size="sm">
      {err && <p role="alert" className="mb-3 text-sm text-rose-700">{err}</p>}
      {shown.length === 0 && <p className="text-sm text-ink-secondary">{feed.items.length ? "Everything here is snoozed." : "Nothing needs you right now."}</p>}
      <ul className="flex flex-col gap-1.5">
        {shown.map((it) => (
          <li key={it.key} className="flex flex-col gap-1.5">
            <ul><Row it={it}>
              <button type="button" aria-expanded={menu === it.key} onClick={() => setMenu(menu === it.key ? null : it.key)} className="hit44 h-[34px] shrink-0 rounded-md px-2 text-label font-medium text-ink-secondary hover:bg-slate-100 max-sm:h-11">Snooze</button>
            </Row></ul>
            {menu === it.key && (
              <div role="group" aria-label={`Snooze: ${it.title}`} className="flex flex-wrap gap-2 pb-1 pl-1">
                {([["tomorrow", "Until tomorrow"], ["week", "For a week"], ["never", "Don't show this kind"]] as const).map(([how, label]) => (
                  <button key={how} type="button" onClick={() => save(acts.onSnooze(it, how))} className="hit44 inline-flex h-[34px] items-center rounded-md bg-white px-3 text-label font-medium text-ink-primary shadow-control hover:bg-slate-50 max-sm:h-11">{label}</button>
                ))}
              </div>
            )}
          </li>
        ))}
      </ul>
      {(snoozed.length > 0 || gone.length > 0) && (
        <div className="mt-6">
          <h4 className="text-label font-medium text-ink-tertiary">Snoozed</h4>
          <p className="mb-2 text-xs text-ink-tertiary">A snoozed row comes back by itself when its number grows.</p>
          <ul className="divide-y divide-hairline">
            {snoozed.map((it) => <li key={it.key} className="flex min-h-[44px] items-center gap-3 text-sm text-ink-secondary"><span className="min-w-0 flex-1 truncate">{it.title}</span><button type="button" onClick={() => save(acts.onBack(it.key))} className="hit44 text-label font-medium text-primary hover:underline">Bring back</button></li>)}
            {gone.map((k) => <li key={k} className="flex min-h-[44px] items-center gap-3 text-sm text-ink-secondary"><span className="min-w-0 flex-1 truncate">{KIND[k] || "Other reminders"}, hidden</span><button type="button" onClick={() => save(acts.onBack(k))} className="hit44 text-label font-medium text-primary hover:underline">Bring back</button></li>)}
          </ul>
        </div>
      )}
    </Drawer>
  );
}
