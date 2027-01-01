import { useEffect, useState } from "react";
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
type Draft = { id: string; agent: string; customer?: string | null; channel: string; recipient?: string | null; body: string };
const AGENT: Record<string, string> = { collections: "Collections", quote_followup: "Quote follow-up", win_back: "Win-back" };
const CHANNEL = (c: string) => (c === "sms" ? "Text" : c === "whatsapp" ? "WhatsApp" : "Email");
export type ReviewTab = "watchdog" | "drafts";

/** How many different people a batch of messages reaches (two messages to one customer is one person). */
export const peopleIn = (ds: Pick<Draft, "id" | "recipient" | "customer">[]) => new Set(ds.map((d) => d.recipient || d.customer || d.id)).size;

// The review panel: what Watchdog found, and the messages waiting for an OK. Same actions as
// before (Why?, Mark reviewed; Send, Discard), now in one place beside Home.
export default function ReviewPanel({ tabs, start, onClose, onChanged }: { tabs: ReviewTab[]; start: ReviewTab; onClose: () => void; onChanged: () => void }) {
  const [tab, setTab] = useState<ReviewTab>(tabs.includes(start) ? start : tabs[0]);
  return (
    <Drawer title="Review" label="Review" onClose={onClose} size="sm"
      tabs={tabs.length > 1 ? <Tabs label="What to review" value={tab} onChange={setTab} tabs={[{ id: "watchdog", label: "Watchdog" }, { id: "drafts", label: "Messages" }]} /> : undefined}>
      {tab === "watchdog" ? <WatchdogList onChanged={onChanged} /> : <DraftList onChanged={onChanged} />}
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

function DraftList({ onChanged }: { onChanged: () => void }) {
  const [items, setItems] = useState<Draft[] | null>(null), [err, setErr] = useState(false), [busy, setBusy] = useState(false), [fail, setFail] = useState("");
  const load = () => { setErr(false); api.get<{ items?: Draft[] }>("/sense/agents/drafts").then((r) => setItems(r.items || [])).catch(() => setErr(true)); };
  useEffect(load, []);
  const act = async (verb: "approve" | "discard", ids: string[]) => {
    setBusy(true); setFail("");
    try { await api.post(`/sense/agents/drafts/${verb}`, { ids }); setItems((x) => (x || []).filter((d) => !ids.includes(d.id))); onChanged(); }
    catch (e: any) { setFail(`${verb === "approve" ? "Nothing was sent" : "Nothing was discarded"}. ${e?.message || "Check your connection and try again."}`); }
    finally { setBusy(false); }
  };
  const sendAll = async () => {
    if (!items?.length) return;
    const n = peopleIn(items);
    if (await confirmDialog(`${plural(items.length, "message")} will go to ${plural(n, "person", "people")}. They are sent inside opening hours.`, { title: `Send ${plural(items.length, "message")}?`, confirmLabel: "Send all" })) act("approve", items.map((d) => d.id));
  };
  if (err) return <BlockFailed what="The messages" onRetry={load} />;
  if (!items) return <div aria-busy="true" className="grid gap-2"><Sk className="h-20 w-full" /><Sk className="h-20 w-full" /></div>;
  if (!items.length) return <p className="text-sm text-ink-secondary">No messages are waiting for your OK.</p>;
  return (
    <div className="grid gap-3">
      <div className="flex gap-2"><ControlButton variant="main" busy={busy} onClick={sendAll} className="max-sm:h-11">Send all</ControlButton><ControlButton busy={busy} onClick={() => act("discard", items.map((d) => d.id))} className="max-sm:h-11">Discard all</ControlButton></div>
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
