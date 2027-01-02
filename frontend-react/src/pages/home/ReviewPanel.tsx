import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import Drawer from "../../components/Drawer";
import Tabs from "../../components/Tabs";
import ControlButton from "../../components/ControlButton";
import { api } from "../../api/client";
import { confirmDialog } from "../../lib/dialog";
import { wholeMoney as money } from "./words";
import { BlockFailed, Sk } from "./parts";
import { plural } from "./words";

type Evidence = { date: string; ref?: string; what: string; pct?: number | null; amount: number };
const FLAG_NOUN: Record<string, string> = { big_discounts: "discount", refunds: "refund", many_refunds: "refund", voids: "cancelled sale", price_overrides: "price change" };
type Flag = { kind?: string; key: string; employee_name: string; title: string; rule: string; count: number; others_median: number | null; amount: number; evidence: Evidence[] };
type Watch = { enabled: boolean; flags: Flag[]; window_days?: number; checked_at?: string; checks?: { key: string; label: string; looked_at: number; flagged: number }[] };
type Draft = { id: string; agent: string; customer?: string | null; customer_id?: string | null; channel: string; recipient?: string | null; body: string };
/** What the server says it did with the messages it was sent. */
type Did = { approved?: number; sent?: number; discarded?: number; failed?: number; expired?: number; not_allowed?: number; send_at?: string | null };
const LIST_MAX = 200;   // the server lists this many at a time
const AGENT: Record<string, string> = { collections: "Collections", quote_followup: "Quote follow-up", win_back: "Win-back" };
const CHANNEL = (c: string) => (c === "sms" ? "Text" : c === "whatsapp" ? "WhatsApp" : "Email");
export type ReviewTab = "watchdog" | "drafts";

/** How many different people a batch of messages reaches: one customer is one person, however
 *  many messages, numbers or addresses. The server names the customer (`customer_id`). */
export const peopleIn = (ds: Pick<Draft, "id" | "recipient" | "customer" | "customer_id">[]) => new Set(ds.map((d) => (d.customer_id ? `c:${d.customer_id}` : d.customer ? `n:${d.customer.trim().toLowerCase()}` : d.recipient || d.id))).size;

// The review panel: what Watchdog found, and the messages waiting for an OK. Same actions as
// before (Why?, Mark reviewed; Send, Discard), now in one place beside Home.
export default function ReviewPanel({ tabs, start, onClose, onChanged, waiting }: { tabs: ReviewTab[]; start: ReviewTab; onClose: () => void; onChanged: () => void; /** How many messages wait in all, as Home last heard. */ waiting?: number }) {
  const [tab, setTab] = useState<ReviewTab>(tabs.includes(start) ? start : tabs[0]);
  return (
    <Drawer title="Review" label="Review" onClose={onClose} size="sm"
      tabs={tabs.length > 1 ? <Tabs label="What to review" value={tab} onChange={setTab} tabs={[{ id: "watchdog", label: "Watchdog" }, { id: "drafts", label: "Messages" }]} /> : undefined}>
      {tab === "watchdog" ? <WatchdogList onChanged={onChanged} /> : <DraftList onChanged={onChanged} waiting={waiting} />}
    </Drawer>
  );
}

function WatchdogList({ onChanged }: { onChanged: () => void }) {
  const [d, setD] = useState<Watch | null>(null), [err, setErr] = useState(false), [open, setOpen] = useState<string | null>(null), [fail, setFail] = useState("");
  const load = () => { setErr(false); api.get<Watch>("/sense/watchdog").then(setD).catch(() => setErr(true)); };
  useEffect(load, []);
  const review = async (key: string) => {
    setFail("");
    try { await api.post("/sense/watchdog/review", { key }); setD((x) => x && { ...x, flags: x.flags.filter((f) => f.key !== key) }); onChanged(); }
    catch (e: any) { setFail(e?.message || "That didn't save. It is still on the list."); }
  };
  if (err) return <BlockFailed what="Watchdog" onRetry={load} />;
  if (!d) return <div aria-busy="true" className="grid gap-2"><Sk className="h-16 w-full" /><Sk className="h-16 w-full" /></div>;
  // Switched off is not an all-clear: nothing was checked.
  if (!d.enabled) return <p className="text-sm text-ink-secondary">Watchdog is switched off, so nothing was checked. <Link to="/settings" className="font-medium text-primary hover:underline">Open Settings</Link></p>;
  return (
    <div className="grid gap-3">
      <p className="text-label text-ink-tertiary">Last {d.window_days || 30} days. Only you see this.</p>
      {fail && <p role="alert" className="text-sm text-rose-700">{fail}</p>}
      {d.flags.length === 0 && <p className="text-sm text-ink-secondary">Nothing unusual{d.checks?.length ? ` in ${plural(d.checks.reduce((s, c) => s + c.looked_at, 0), "record")} checked` : ""}.</p>}
      {d.flags.map((f) => (
        <div key={f.key} className="rounded-lg border border-amber-200 bg-amber-50/60 px-3.5 py-3">
          <div className="flex flex-wrap items-baseline gap-x-2">
            <span className="text-sm font-semibold text-amber-900">{f.title}</span>
            <span className="text-label tabular-nums text-amber-900/80">{f.count > 1 ? `${plural(f.count, FLAG_NOUN[f.kind || ""] || "time")}, ${money(f.amount)} in all` : money(f.amount)}</span>
            <button type="button" onClick={() => setOpen(open === f.key ? null : f.key)} aria-expanded={open === f.key} className="hit44 ml-auto text-label text-amber-900 underline decoration-dotted">Why?</button>
          </div>
          {open === f.key && (
            <div className="mt-2 space-y-1 text-label text-amber-900/90">
              <p>{f.rule}.{f.others_median != null ? ` ${f.employee_name}: ${f.count}; others usually ${f.others_median}.` : ""} This is a pattern worth a conversation, not a conclusion.</p>
              <ul className="list-disc pl-4">{f.evidence.map((e, i) => <li key={i}>{[e.date, e.ref, `${e.what}${e.pct != null ? ` (${e.pct}%)` : ""}`, money(e.amount)].filter(Boolean).join(", ")}</li>)}</ul>
            </div>
          )}
          <div className="mt-2.5"><ControlButton onClick={() => review(f.key)} className="max-sm:h-11">Mark reviewed</ControlButton></div>
        </div>
      ))}
    </div>
  );
}

function DraftList({ onChanged, waiting }: { onChanged: () => void; waiting?: number }) {
  const [items, setItems] = useState<Draft[] | null>(null), [err, setErr] = useState(false), [busy, setBusy] = useState(false), [fail, setFail] = useState(""), [said, setSaid] = useState("");
  const asking = useRef(false), seq = useRef(0);
  // How many wait in all and how many people they are for, as the list itself says (it stops at 200).
  const [all, setAll] = useState<{ total: number; people?: number } | null>(null);
  const total = all?.total ?? waiting;
  // The list on screen is always the server's: it is asked for again after every action, so a
  // message that went, expired or was handled on another screen is never left standing here.
  const load = (quiet = false) => {
    const mine = ++seq.current;
    if (!quiet) setErr(false);
    return api.get<{ items?: Draft[]; total?: number; people?: number }>("/sense/agents/drafts").then((r) => { if (mine === seq.current) { setItems(r.items || []); setAll(r.total != null ? { total: r.total, people: r.people } : null); } }, () => { if (mine === seq.current && !quiet) setErr(true); });
  };
  useEffect(() => { load(); }, []);   // eslint-disable-line react-hooks/exhaustive-deps
  const act = async (verb: "approve" | "discard", ids: string[]) => {
    setBusy(true); setFail(""); setSaid("");
    const sent = verb === "approve";
    try {
      const did = await api.post<Did>(`/sense/agents/drafts/${verb}`, { ids });
      // Said from the server's answer, never from what was asked for.
      const n = Math.min(ids.length, Number(sent ? did?.sent ?? did?.approved : did?.discarded) || 0), not = ids.length - n;
      const old = Math.min(not, Number(did?.expired) || 0), barred = Math.min(not - old, Number(did?.not_allowed) || 0), gone = Math.min(not - old - barred, Number(did?.failed) || 0);
      const done = sent ? "sent" : "discarded";
      const why = [
        old ? (old === 1 ? "1 was too old to send and was taken off the list." : `${old} were too old to send and were taken off the list.`) : "",
        barred ? (barred === 1 ? "1 is about a job you can't see." : `${barred} are about jobs you can't see.`) : "",
        gone ? (gone === 1 ? "1 was already sent or discarded by someone else." : `${gone} were already sent or discarded by someone else.`) : "",
        not > old + barred + gone ? "What is still waiting is listed below." : "",
      ].filter(Boolean).join(" ");
      setSaid(not === 0 ? (ids.length > 1 ? `${n} ${done}.` : "") : `${n} ${done}, ${not} not ${done}.${why ? ` ${why}` : ""}`);
      setItems((x) => (not === 0 ? (x || []).filter((d) => !ids.includes(d.id)) : x));
    } catch (e: any) {
      // No answer (a timeout, the line dropped): the server may have done it. That is said, not guessed.
      if (!e?.status) setFail(`No answer came back, so it isn't known whether ${ids.length === 1 ? "this was" : "these were"} ${sent ? "sent" : "discarded"}. The list below is what is still waiting.`);
      else setFail(`${sent ? "Nothing was sent" : "Nothing was discarded"}. ${e?.message || "Check your connection and try again."}`);
    } finally {
      await load(true);
      setBusy(false); onChanged();
    }
  };
  // One box per click: a double click must not ask twice or send twice.
  const ask = async (verb: "approve" | "discard") => {
    if (!items?.length || asking.current || busy) return;
    asking.current = true;
    try {
      // The people are counted by customer. When everything that waits is on screen the server's own count is used.
      const n = all?.people != null && all.total === items.length ? all.people : peopleIn(items);
      const msgs = plural(items.length, "message"), more = total != null && total > items.length ? ` ${total - items.length} more are waiting after these.` : "";
      const ok = verb === "approve"
        ? await confirmDialog(`${msgs} will go to ${plural(n, "person", "people")}. They are sent inside opening hours.${more}`, { title: `Send ${msgs}?`, confirmLabel: "Send all" })
        : await confirmDialog(`${msgs} for ${plural(n, "person", "people")} will be thrown away and not sent. This can't be undone.${more}`, { title: `Discard ${msgs}?`, confirmLabel: "Discard all", danger: true });
      if (ok) await act(verb, items.map((d) => d.id));
    } finally { asking.current = false; }
  };
  const more = items && total != null && items.length >= LIST_MAX && total > items.length ? total : 0;
  if (err) return <BlockFailed what="The messages" onRetry={load} />;
  if (!items) return <div aria-busy="true" className="grid gap-2"><Sk className="h-20 w-full" /><Sk className="h-20 w-full" /></div>;
  if (!items.length) return <div className="grid gap-3">{said && <p role="status" className="text-sm text-ink-primary">{said}</p>}{fail && <p role="alert" className="text-sm text-rose-700">{fail}</p>}<p className="text-sm text-ink-secondary">No messages are waiting for your OK.</p></div>;
  return (
    <div className="grid gap-3">
      <div className="flex gap-2"><ControlButton variant="main" busy={busy} onClick={() => ask("approve")} className="max-sm:h-11">Send all</ControlButton><ControlButton busy={busy} onClick={() => ask("discard")} className="max-sm:h-11">Discard all</ControlButton></div>
      {more > 0 && <p className="text-label text-ink-tertiary">The first {items.length} of {more} are shown. The rest show here as these are sent or discarded.</p>}
      {said && <p role="status" className="text-sm text-ink-primary">{said}</p>}
      {fail && <p role="alert" className="text-sm text-rose-700">{fail}</p>}
      <ul className="divide-y divide-hairline">
        {items.map((d) => (
          <li key={d.id} className="py-3">
            <div className="flex flex-wrap items-baseline gap-x-2 text-label text-ink-tertiary">
              <span className="text-sm font-medium text-ink-primary">{d.customer || "Customer"}</span><span>{AGENT[d.agent] || "Message"}, {CHANNEL(d.channel)}</span>
              <span className="ml-auto flex gap-3"><button type="button" disabled={busy} onClick={() => act("approve", [d.id])} className="hit44 font-medium text-primary hover:underline disabled:text-ink-disabled">Send</button><button type="button" disabled={busy} onClick={() => act("discard", [d.id])} className="hit44 font-medium text-ink-secondary hover:underline disabled:text-ink-disabled">Discard</button></span>
            </div>
            <p className="mt-1 whitespace-pre-line text-sm text-ink-primary">{d.body}</p>
          </li>
        ))}
      </ul>
      <p className="text-xs text-ink-tertiary">Sent inside opening hours. A customer who replies STOP or unsubscribes before then won't get it.</p>
    </div>
  );
}
