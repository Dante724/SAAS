import SkeletonRows from "../../components/SkeletonRows";
import TeklySelect from "../../components/TeklySelect";
import { humanize } from "../../lib/humanize";
import { fmtServerTime } from "../../lib/serverTime";
import { useEffect, useRef, useState } from "react";
import Shell, { M } from "../../components/Shell";
import { api } from "../../api/client";
import { useMe } from "../../context/Me";
import { Avatar } from "../orders/look";
import { hueText, tint } from "../../lib/tint";
import { clickableRow } from "../../lib/clickable";
import { theadRowClass } from "../../components/Table";
import { TeamNoteEntry } from "../../components/TeamNotes";
import { newKey } from "../../go/lib/photos";
import { needsPermission } from "../../components/permissionText";
import { buttonClass } from "../../components/Button";

export type ChatStatus = "new" | "reply_needed" | "replied" | "completed";
type Thread = { id: string; channel?: string; contact_phone?: string; contact_name?: string; client_name?: string; last_body?: string; last_message_at?: string; order_id?: string | null; status?: ChatStatus; is_spam?: boolean };
type Counts = Partial<Record<ChatStatus | "all" | "spam", number>>;
// A tab is a status filter over the inbox, or the Spam folder.
export type Tab = "all" | ChatStatus | "spam";
type Msg = { id: string; kind?: "message" | "note"; direction?: string; body?: string; status?: string; author?: string | null; created_at?: string };

const CH: Record<string, string> = { whatsapp: "WhatsApp", sms: "SMS", email: "Email", instagram: "Instagram", facebook: "Facebook", telegram: "Telegram", web: "Web" };
const QUICK = ["On our way to diagnose it now.", "It's ready for pickup!", "Your estimate is approved — starting the repair.", "Can you confirm a good time to call?"];
// Soft-tint pills in fixed hues (same palette as status colours), so every status reads the same in light and dark.
export const STATUS: Record<ChatStatus, { label: string; hue: string }> = {
  new: { label: "New", hue: "#378ADD" },
  reply_needed: { label: "Reply needed", hue: "#BA7517" },
  replied: { label: "Replied", hue: "#1D9E75" },
  completed: { label: "Completed", hue: "#888780" },
};
const SPAM_HUE = "#D85A30";
export const TABS: [Tab, string][] = [["all", "All"], ["new", "New"], ["reply_needed", "Reply needed"], ["replied", "Replied"], ["completed", "Completed"], ["spam", "Spam"]];
export const threadsUrl = (tab: Tab) => (tab === "spam" ? "/chats/threads?folder=spam" : `/chats/threads?status=${tab}`);
const EMPTY: Record<Tab, string> = {
  all: "No conversations yet. Messages from customers land here.", new: "No new conversations.", reply_needed: "Nobody is waiting on a reply.",
  replied: "No replied conversations.", completed: "No completed conversations.", spam: "Spam is empty.",
};
const fmt = (iso?: string) => fmtServerTime(iso);
// QA 12-13 bug 18: with no provider for the channel the server keeps the reply as not delivered.
// Worded by channel: texts and WhatsApp need a texting service, email an email service, and
// Facebook / Instagram a connected page.
export function notDeliveredText(channel?: string | null): string {
  const why = channel === "sms" || channel === "whatsapp" ? "no texting service is set up"
    : channel === "email" ? "no email service is set up" : "this channel isn't connected";
  return `Not delivered: ${why} (Settings › Integrations)`;
}
const msgStatus = (s?: string, channel?: string | null) => (s === "not_delivered" ? notDeliveredText(channel) : s ? humanize(s) : "");
const NO_NEW_CHAT = needsPermission("Reply to customers from the inbox", "New chat");
const NEW_CHANNELS: [string, string][] = [["sms", "SMS"], ["whatsapp", "WhatsApp"]];
const fieldCls = "glass-input rounded-xl px-3 py-2 text-sm text-ink-primary";

function Pill({ hue, children }: { hue: string; children: React.ReactNode }) {
  return <span className="inline-flex items-center px-2 py-0.5 rounded-full text-[11px] font-semibold whitespace-nowrap" style={{ background: tint(hue), color: hueText(hue) }}>{children}</span>;
}
export function StatusBadge({ status }: { status?: ChatStatus }) {
  const s = STATUS[status || "new"];
  return <Pill hue={s.hue}>{s.label}</Pill>;
}

// A long quick reply is cut at a word, never mid-word ("…when we start…", not "…when we starti…").
function shortReply(q: string, max = 34) {
  if (q.length <= max) return q;
  const cut = q.slice(0, max);
  const sp = cut.lastIndexOf(" ");
  return `${(sp > 12 ? cut.slice(0, sp) : cut).replace(/[\s,.;:\u2014\u2013-]+$/, "")}…`;
}
export default function ChatsHub() {
  const { can } = useMe();
  const canManage = can("can_manage_chats");
  const canReply = can("can_reply_customer");
  // W6: start a conversation (POST /chats/threads). null = form closed.
  const [newChat, setNewChat] = useState<{ channel: string; phone: string; name: string; busy: boolean; err: string | null } | null>(null);
  // Bug 18: one send at a time, each with its own idempotency key (kept for a retry of the same text).
  const [sending, setSending] = useState(false);
  const sendKey = useRef<{ body: string; tid: string; key: string } | null>(null);
  const [threads, setThreads] = useState<Thread[] | null>(null);
  const [loadErr, setLoadErr] = useState<string | null>(null);
  const [tab, setTab] = useState<Tab>("all");
  const [counts, setCounts] = useState<Counts>({});
  const [busy, setBusy] = useState(false);
  const [layout, setLayout] = useState<"split" | "list">("split");
  const [channel, setChannel] = useState("");
  const [sel, setSel] = useState<Thread | null>(null);
  // Messages are kept with the chat they belong to, so a slow reply for one customer can never show
  // under another's name (B10): only the open chat's messages render.
  const [thread, setThread] = useState<{ id: string | null; items: Msg[] }>({ id: null, items: [] });
  const msgs = thread.id && thread.id === sel?.id ? thread.items : [];
  const clearMsgs = () => setThread({ id: null, items: [] });
  // The latest list / conversation request; an answer to an older one is dropped.
  const loadSeq = useRef(0);
  const openSeq = useRef(0);
  const selId = useRef<string | null>(null);
  selId.current = sel?.id ?? null;
  // The composer keeps a draft per conversation: one shared box let a reply typed for one
  // customer go to the next chat you opened.
  const [drafts, setDrafts] = useState<Record<string, string>>({});
  const text = (sel && drafts[sel.id]) || "";
  const setDraft = (id: string, v: string | ((t: string) => string)) =>
    setDrafts((d) => ({ ...d, [id]: typeof v === "function" ? v(d[id] || "") : v }));
  const setText = (v: string | ((t: string) => string)) => { if (sel) setDraft(sel.id, v); };
  const [convMenu, setConvMenu] = useState(false);
  const [more, setMore] = useState(false);
  // Escape closes whichever thread menu is open (keyboard users can't reach the backdrop).
  useEffect(() => {
    if (!more && !convMenu) return;
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") { setMore(false); setConvMenu(false); } };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [more, convMenu]);
  const [toast, setToast] = useState<string | null>(null);
  const composerRef = useRef<HTMLInputElement>(null);
  const flash = (m: string) => { setToast(m); setTimeout(() => setToast(null), 2600); };

  // Reload the current tab (and its counts); keep the open conversation in sync with the server copy.
  function load(t: Tab = tab, keep: string | null = sel?.id ?? null) {
    setLoadErr(null);
    const seq = ++loadSeq.current;
    return api.get<{ items: Thread[]; counts?: Counts }>(threadsUrl(t)).then((r) => {
      if (seq !== loadSeq.current) return;
      const items = r.items || [];
      setThreads(items); setCounts(r.counts || {});
      const still = keep ? items.find((x) => x.id === keep) : null;
      if (still) { if (still.id === selId.current) setSel(still); }
      else if (keep === null && items[0] && window.matchMedia?.("(min-width: 768px)")?.matches !== false) open(items[0]);
    }).catch((e: any) => { if (seq !== loadSeq.current) return; setThreads([]); setLoadErr(e?.message || "Couldn't load conversations"); });
  }
  useEffect(() => { load(); }, []);  // eslint-disable-line
  function pickTab(t: Tab) { setTab(t); setThreads(null); setSel(null); clearMsgs(); load(t, null); }
  async function update(patch: { status?: ChatStatus; is_spam?: boolean }, done: string) {
    if (!sel || busy) return;
    setBusy(true); setMore(false);
    try {
      const t = await api.patch<Thread>(`/chats/threads/${sel.id}`, patch);
      flash(done);
      // Spam / restore moves the chat out of this list; a status change may too (filtered tab).
      const leaves = patch.is_spam !== undefined || (tab !== "all" && tab !== "spam" && t.status !== tab);
      if (selId.current !== sel.id) { await load(tab, selId.current); return; }   // moved on to another chat meanwhile
      if (leaves) { setSel(null); clearMsgs(); await load(tab, ""); } else { setSel((cur) => (cur?.id === t.id ? { ...cur, ...t } : cur)); await load(tab, sel.id); }
    } catch (e: any) { flash(`Failed: ${e.message}`); }
    finally { setBusy(false); }
  }
  function open(t: Thread) {
    const seq = ++openSeq.current;
    selId.current = t.id;
    setSel(t); setConvMenu(false); setMore(false);
    setThread((cur) => (cur.id === t.id ? cur : { id: t.id, items: [] }));   // a reload of the same chat keeps what's shown
    const got = (items: Msg[]) => { if (seq === openSeq.current) setThread({ id: t.id, items }); };
    api.get<{ items: Msg[] }>(`/chats/threads/${t.id}/messages`).then((r) => got(r.items || [])).catch(() => got([]));
  }
  async function send(body?: string) {
    const b = (body ?? text).trim(); if (!b || !sel || sending) return;
    if (!sendKey.current || sendKey.current.body !== b || sendKey.current.tid !== sel.id) sendKey.current = { body: b, tid: sel.id, key: newKey() };
    setSending(true);
    try {
      const r = await api.postOnce<{ thread_status?: ChatStatus }>(`/chats/threads/${sel.id}/send`, { body: b }, sendKey.current.key);
      sendKey.current = null;
      setDraft(sel.id, (cur) => (cur.trim() === b ? "" : cur));   // clears the chat it went to
      // The reply may move the chat out of a filtered tab; keep its header status true anyway.
      const now = { ...sel, status: r?.thread_status || sel.status };
      if (selId.current !== sel.id) { load(tab, selId.current); return; }   // moved on to another chat meanwhile
      open(now); load(tab, sel.id);
    } catch (e: any) { flash(`Failed: ${e.message}`); }
    finally { setSending(false); }
  }
  async function startChat() {
    if (!newChat || newChat.busy) return;
    const phone = newChat.phone.trim();
    if (!phone) { setNewChat({ ...newChat, err: "Enter the customer's phone number" }); return; }
    setNewChat({ ...newChat, busy: true, err: null });
    try {
      const t = await api.post<Thread>("/chats/threads", { channel: newChat.channel, contact_phone: phone, contact_name: newChat.name.trim() || null });
      setNewChat(null); setLayout("split");
      if (tab !== "all") { setTab("all"); }
      open(t); load("all", t.id);
      requestAnimationFrame(() => composerRef.current?.focus());
    } catch (e: any) { setNewChat((c) => (c ? { ...c, busy: false, err: e?.message || "Couldn't start the chat" } : c)); }
  }
  // A quick reply is a starting point: it lands in the composer so it can be edited before sending.
  function insertQuick(q: string) {
    setText((t) => (t.trim() ? `${t.trimEnd()} ${q}` : q));
    requestAnimationFrame(() => composerRef.current?.focus());
  }
  async function convert(kind: "order" | "estimate" | "inquiry") {
    if (!sel) return; setConvMenu(false);
    try {
      if (kind === "inquiry") { await api.post(`/chats/threads/${sel.id}/to-lead`, {}); flash("Inquiry created from chat"); }
      else { const r = await api.post<any>(`/chats/threads/${sel.id}/to-order${kind === "estimate" ? "?is_estimate=true" : ""}`, {}); flash(`${kind === "estimate" ? "Estimate" : "Work order"} ${r.order_number} created`); }
      load();
    } catch (e: any) { flash(`Failed: ${e.message}`); }
  }
  const nameOf = (t: Thread) => t.client_name || t.contact_name || t.contact_phone || "Unknown";
  const shown = (threads || []).filter((t) => !channel || t.channel === channel);
  const chName = (t: Thread) => CH[t.channel || "web"] || t.channel;

  const emptyNote = (
    <div className="px-6 py-10 text-center">
      <M n={tab === "spam" ? "report" : "chat"} c="text-2xl text-ink-placeholder" />
      <p className="text-xs text-ink-secondary mt-1.5 max-w-[240px] mx-auto leading-relaxed">{EMPTY[tab]}</p>
    </div>
  );

  return (
    <Shell title="Chats">
      <div className="px-4 md:px-6 pt-3 pb-2 border-b border-slate-200/60 flex items-center gap-2 flex-shrink-0">
        <button type="button" onClick={() => setNewChat({ channel: "sms", phone: "", name: "", busy: false, err: null })} disabled={!canReply}
          title={canReply ? undefined : NO_NEW_CHAT} className={buttonClass("primary", "sm")}><M n="add" c="text-sm" />New chat</button>
        <div className="h-9 flex items-center bg-slate-100 p-0.5 rounded-xl border border-slate-200/60 text-xs">
          <button onClick={() => setLayout("split")} className={`h-full px-2.5 rounded-lg font-semibold flex items-center gap-1.5 ${layout === "split" ? "bg-white text-ink-primary shadow-xs" : "text-ink-tertiary hover:text-ink-primary"}`}><M n="chat_bubble" c="text-xs" />Conversation</button>
          <button onClick={() => setLayout("list")} className={`h-full px-2.5 rounded-lg font-semibold flex items-center gap-1.5 ${layout === "list" ? "bg-white text-ink-primary shadow-xs" : "text-ink-tertiary hover:text-ink-primary"}`}><M n="table_rows" c="text-xs" />List</button>
        </div>
        <TeklySelect aria-label="Channel" value={channel} onChange={(e) => setChannel(e.target.value)} className={`${fieldCls} h-9 pr-8`}><option value="">All channels</option>{Object.entries(CH).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</TeklySelect>
      </div>
      <div role="tablist" aria-label="Chat status" className="px-4 md:px-6 py-2 border-b border-slate-200/60 flex items-center gap-1 overflow-x-auto flex-shrink-0">
        {TABS.map(([k, label]) => {
          const n = counts[k] ?? 0;
          return (
            <button key={k} role="tab" aria-selected={tab === k} onClick={() => pickTab(k)}
              className={`px-3 py-1.5 rounded-lg text-xs font-semibold whitespace-nowrap flex items-center gap-1.5 border transition-colors ${tab === k ? "bg-white text-ink-primary border-slate-300 shadow-2xs" : "border-transparent text-ink-secondary hover:text-ink-primary hover:bg-slate-100"}`}>
              {k === "spam" && <M n="report" c="text-xs" />}{label}
              {n > 0 && <span className="tabular-nums text-[11px] font-medium text-ink-tertiary">{n}</span>}
            </button>
          );
        })}
      </div>

      {layout === "list" ? (
        <div className="flex-1 overflow-y-auto p-4 md:p-6">
          <div className="bg-white rounded-2xl border border-slate-200/90 shadow-clay-card overflow-x-auto">
            <table className="w-full min-w-[720px] text-left border-collapse text-xs">
              <thead><tr className={theadRowClass}>
                <th className="py-3 px-4">Contact</th><th className="py-3 px-4">Status</th><th className="py-3 px-4">Channel</th><th className="py-3 px-4">Last message</th><th className="py-3 px-4">When</th><th className="py-3 px-4">Linked</th>
              </tr></thead>
              <tbody className="divide-y divide-slate-100 text-ink-secondary">
                {!threads && <SkeletonRows cols={6} />}
                {loadErr && <tr><td colSpan={6} className="py-6 px-4 text-rose-600">{loadErr} <button onClick={() => load()} className="ml-2 font-semibold text-primary hover:underline">Try again</button></td></tr>}
                {threads && !loadErr && shown.length === 0 && <tr><td colSpan={6}>{emptyNote}</td></tr>}
                {shown.map((t) => {
                  const waiting = !t.is_spam && t.status === "reply_needed";
                  return (
                    <tr key={t.id} {...clickableRow(() => { setLayout("split"); open(t); })} className="hover:bg-slate-50 cursor-pointer">
                      <td className="py-2.5 px-4 relative">
                        {waiting && <span aria-hidden className="absolute left-0 top-2 bottom-2 w-0.5 rounded-full" style={{ background: STATUS.reply_needed.hue }} />}
                        <span className="flex items-center gap-2.5"><Avatar name={nameOf(t)} size={26} /><span className={`text-ink-primary ${waiting ? "font-semibold" : "font-medium"}`}>{nameOf(t)}</span></span>
                      </td>
                      <td className="py-2.5 px-4">{t.is_spam ? <Pill hue={SPAM_HUE}>Spam</Pill> : <StatusBadge status={t.status} />}</td>
                      <td className="py-2.5 px-4 text-ink-tertiary">{chName(t)}</td>
                      <td className="py-2.5 px-4 text-ink-tertiary truncate max-w-[320px]">{t.last_body || "—"}</td>
                      <td className="py-2.5 px-4 tabular-nums whitespace-nowrap">{fmt(t.last_message_at)}</td>
                      <td className="py-2.5 px-4">{t.order_id ? <span className="text-primary font-medium">Work order</span> : "—"}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </div>
      ) : (
      <div className="flex-1 overflow-hidden flex">
        {/* thread list */}
        <aside className={`w-full md:w-80 flex-shrink-0 border-r border-slate-200/80 bg-white flex-col ${sel ? "hidden md:flex" : "flex"}`}>
          <div className="px-4 py-2.5 border-b border-slate-100 text-xs font-semibold text-ink-secondary">
            Conversations{threads && !loadErr ? <span className="text-ink-tertiary font-medium tabular-nums"> · {shown.length}</span> : null}
          </div>
          <div className="flex-1 overflow-y-auto">
            {!threads && <div className="p-4 text-xs text-ink-tertiary">Loading…</div>}
            {loadErr && <div className="p-6 text-xs text-rose-600 text-center">{loadErr}<br /><button onClick={() => load()} className="mt-2 font-semibold text-primary hover:underline">Try again</button></div>}
            {threads && !loadErr && shown.length === 0 && emptyNote}
            {shown.map((t) => {
              const waiting = !t.is_spam && t.status === "reply_needed";
              return (
                <button key={t.id} onClick={() => open(t)} className={`relative w-full text-left px-4 py-3 border-b border-slate-100 transition-colors ${sel?.id === t.id ? "bg-slate-100/80" : "hover:bg-slate-50"}`}>
                  {waiting && <span aria-hidden className="absolute left-0 top-2.5 bottom-2.5 w-[3px] rounded-r-full" style={{ background: STATUS.reply_needed.hue }} />}
                  <div className="flex items-start gap-3">
                    <Avatar name={nameOf(t)} size={36} />
                    <div className="flex-1 min-w-0">
                      <div className="flex items-baseline justify-between gap-2">
                        <span className={`text-[13px] text-ink-primary truncate ${waiting ? "font-semibold" : "font-medium"}`}>{nameOf(t)}</span>
                        <span className="text-[11px] text-ink-tertiary tabular-nums flex-shrink-0">{fmt(t.last_message_at)}</span>
                      </div>
                      <div className="flex items-center gap-2 mt-0.5">
                        <span className={`text-xs truncate flex-1 min-w-0 ${waiting ? "text-ink-secondary" : "text-ink-tertiary"}`}><span className="font-medium">{chName(t)}</span> · {t.last_body || t.contact_phone}</span>
                        {!t.is_spam && t.status && t.status !== "completed" && <span className="flex-shrink-0"><StatusBadge status={t.status} /></span>}
                      </div>
                    </div>
                  </div>
                </button>
              );
            })}
          </div>
        </aside>

        {/* conversation */}
        <div className={`flex-1 min-w-0 flex-col ${sel ? "flex" : "hidden md:flex"}`}>
          {!sel ? (
            <div className="flex-1 grid place-items-center text-center bg-canvas px-6">
              <div>
                <M n="chat" c="text-3xl text-ink-placeholder" />
                <p className="text-sm text-ink-secondary mt-2 max-w-[260px] leading-relaxed">Pick a conversation to reply, or turn it into a work order.</p>
              </div>
            </div>
          ) : (
            <>
              <div className="px-3 md:px-6 py-3 border-b border-slate-200/80 bg-white flex flex-wrap items-center gap-x-3 gap-y-2">
                <button onClick={() => setSel(null)} aria-label="Back to conversations" className="md:hidden w-10 h-10 -ml-1 rounded-lg flex items-center justify-center text-ink-secondary hover:bg-slate-100 shrink-0"><M n="arrow_back" c="text-base" /></button>
                <Avatar name={nameOf(sel)} size={36} />
                <div className="min-w-0 flex-1">
                  <div className="flex items-center gap-2 min-w-0"><h3 className="text-sm font-semibold text-ink-primary truncate">{nameOf(sel)}</h3>{sel.is_spam ? <Pill hue={SPAM_HUE}>Spam</Pill> : <StatusBadge status={sel.status} />}</div>
                  <p className="text-xs text-ink-tertiary truncate tabular-nums">{chName(sel)}{sel.contact_phone ? ` · ${sel.contact_phone}` : ""}</p>
                </div>
                <div className="w-full sm:w-auto flex items-center justify-end gap-1.5 flex-shrink-0">
                  {canManage && sel.is_spam && (
                    <button onClick={() => update({ is_spam: false }, "Moved back to the inbox")} disabled={busy} className="h-9 px-3 rounded-lg border border-slate-200 bg-white text-xs font-semibold text-ink-primary hover:bg-slate-50 hover:border-slate-300 flex items-center gap-1.5"><M n="undo" c="text-sm" />Not spam</button>
                  )}
                  {canManage && !sel.is_spam && sel.status !== "completed" && (
                    <button onClick={() => update({ status: "completed" }, "Marked as completed")} disabled={busy} className="h-9 px-3 rounded-lg border border-slate-200 bg-white text-xs font-semibold text-ink-primary hover:bg-slate-50 hover:border-slate-300 flex items-center gap-1.5 disabled:opacity-50"><M n="check" c="text-sm" />Complete</button>
                  )}
                  {/* Create split button */}
                  <div className="relative">
                    {sel.order_id ? (
                      <span className="h-9 text-xs font-semibold px-3 rounded-lg flex items-center gap-1.5" style={{ background: tint(STATUS.replied.hue), color: hueText(STATUS.replied.hue) }}><M n="check_circle" c="text-sm" />Linked to a work order</span>
                    ) : (
                      <>
                        <button onClick={() => { setConvMenu((v) => !v); setMore(false); }} aria-expanded={convMenu} className="h-9 px-3.5 rounded-lg bg-primary text-white text-xs font-semibold hover:bg-primary-container flex items-center gap-1.5"><M n="add" c="text-sm" />Create<M n="expand_more" c="text-sm" /></button>
                        {convMenu && (<>
                          <div className="fixed inset-0 z-10" aria-hidden="true" onClick={() => setConvMenu(false)} />
                          <div className="absolute top-full right-0 mt-1.5 bg-white border border-slate-200 rounded-xl shadow-menu p-1 w-48 z-20">
                            <button onClick={() => convert("order")} className="flex items-center gap-2 w-full text-left px-2.5 py-2 rounded-lg hover:bg-slate-50 text-xs font-medium text-ink-primary"><M n="handyman" c="text-sm text-ink-tertiary" />Work order</button>
                            <button onClick={() => convert("estimate")} className="flex items-center gap-2 w-full text-left px-2.5 py-2 rounded-lg hover:bg-slate-50 text-xs font-medium text-ink-primary"><M n="request_quote" c="text-sm text-ink-tertiary" />Estimate</button>
                            <button onClick={() => convert("inquiry")} className="flex items-center gap-2 w-full text-left px-2.5 py-2 rounded-lg hover:bg-slate-50 text-xs font-medium text-ink-primary"><M n="contact_support" c="text-sm text-ink-tertiary" />Inquiry</button>
                          </div>
                        </>)}
                      </>
                    )}
                  </div>
                  {canManage && !sel.is_spam && (
                    <div className="relative">
                      <button onClick={() => { setMore((v) => !v); setConvMenu(false); }} aria-label="More actions" aria-expanded={more} className="w-9 h-9 rounded-lg grid place-items-center text-ink-secondary border border-slate-200 bg-white hover:bg-slate-50 hover:text-ink-primary"><M n="more_vert" c="text-base" /></button>
                      {more && (<>
                        <div className="fixed inset-0 z-10" aria-hidden="true" onClick={() => setMore(false)} />
                        <div className="absolute top-full right-0 mt-1.5 bg-white border border-slate-200 rounded-xl shadow-menu p-1 w-56 z-20">
                          <label className="block px-2.5 pt-2 pb-1 text-xs font-medium text-ink-tertiary" htmlFor="chat-status">Status</label>
                          <div className="px-2.5 pb-2">
                            <TeklySelect id="chat-status" aria-label="Chat status" value={sel.status || "new"} disabled={busy}
                              onChange={(e) => update({ status: e.target.value as ChatStatus }, `Marked as ${STATUS[e.target.value as ChatStatus].label.toLowerCase()}`)}
                              className={`${fieldCls} w-full`}>
                              {(Object.keys(STATUS) as ChatStatus[]).map((k) => <option key={k} value={k}>{STATUS[k].label}</option>)}
                            </TeklySelect>
                          </div>
                          <div className="border-t border-slate-100 my-1" />
                          <button onClick={() => update({ is_spam: true }, "Moved to spam")} disabled={busy} className="flex items-center gap-2 w-full text-left px-2.5 py-2 rounded-lg hover:bg-rose-50 text-xs font-medium text-rose-600"><M n="report" c="text-sm" />Mark as spam</button>
                        </div>
                      </>)}
                    </div>
                  )}
                </div>
              </div>
              <div className="flex-1 overflow-y-auto p-3 md:p-6 space-y-3 bg-canvas">
                {msgs.length === 0 && <p className="text-xs text-ink-tertiary text-center pt-6">No messages yet. Send the first one below.</p>}
                {msgs.map((m) => {
                  // P2-12: the job's / customer's team notes, internal (written from their note box, never sent)
                  if (m.kind === "note") return <div key={m.id} className="max-w-[85%] md:max-w-[70%] mx-auto w-full"><TeamNoteEntry note={{ id: m.id, body: m.body || "", author: m.author, created_at: m.created_at }} /></div>;
                  const out = m.direction === "out" || m.direction === "outbound";
                  return (
                    <div key={m.id} className={`flex flex-col max-w-[85%] md:max-w-[70%] ${out ? "ml-auto items-end" : "items-start"}`}>
                      <div className={`px-3 py-2 rounded-2xl text-[13px] leading-relaxed ${out ? "bg-primary text-white rounded-br-md" : "bg-white border border-slate-200 text-ink-primary rounded-bl-md shadow-2xs"}`}>{m.body}</div>
                      <span className={`text-[11px] mt-1 tabular-nums ${m.status === "not_delivered" ? "text-rose-600" : "text-ink-tertiary"}`}>{fmt(m.created_at)}{m.status ? ` · ${msgStatus(m.status, sel.channel)}` : ""}</span>
                    </div>
                  );
                })}
              </div>
              {/* quick replies */}
              <div className="px-3 md:px-4 pt-2.5 flex items-center gap-1.5 overflow-x-auto md:flex-wrap border-t border-slate-200/80 bg-white">
                <span className="text-xs font-medium text-ink-tertiary mr-0.5 flex-shrink-0">Quick replies</span>
                {QUICK.map((q) => <button key={q} title={q} onClick={() => insertQuick(q)} className="flex-shrink-0 px-2.5 py-1 rounded-lg border border-slate-200 bg-white hover:bg-slate-50 hover:border-slate-300 text-ink-secondary hover:text-ink-primary text-xs">{shortReply(q)}</button>)}
              </div>
              <div className="p-3 md:p-4 pt-2 bg-white flex items-center gap-2">
                {/* No channel can send images yet, so there is no attach button (it could only ever fail). */}
                <input ref={composerRef} value={text} onChange={(e) => setText(e.target.value)} onKeyDown={(e) => e.key === "Enter" && send()} className={`${fieldCls} flex-1 min-w-0 h-10`} placeholder="Message…" />
                <button onClick={() => send()} disabled={!text.trim() || sending} className="h-10 px-4 rounded-xl bg-primary text-white text-xs font-semibold hover:bg-primary-container disabled:opacity-50 flex items-center gap-1.5"><span>{sending ? "Sending…" : "Send"}</span><M n="send" c="text-sm" /></button>
              </div>
            </>
          )}
        </div>
      </div>
      )}
      {newChat && (
        <div className="fixed inset-0 z-50 grid place-items-center p-4">
          <div className="absolute inset-0 bg-ink-primary/30" aria-hidden="true" onClick={() => !newChat.busy && setNewChat(null)} />
          <form role="dialog" aria-modal="true" aria-label="New chat" onSubmit={(e) => { e.preventDefault(); startChat(); }}
            className="relative w-full max-w-sm rounded-2xl border border-slate-200 bg-white p-5 shadow-menu space-y-3">
            <h2 className="text-sm font-semibold text-ink-primary">New chat</h2>
            {newChat.err && <p role="alert" className="rounded-lg bg-rose-50 border border-rose-200 text-rose-700 text-xs px-3 py-2">{newChat.err}</p>}
            <div><label htmlFor="nc-channel" className="block text-xs font-medium text-ink-secondary mb-1">Channel</label>
              <TeklySelect id="nc-channel" value={newChat.channel} onChange={(e) => setNewChat({ ...newChat, channel: e.target.value })} className={`${fieldCls} w-full`}>
                {NEW_CHANNELS.map(([k, l]) => <option key={k} value={k}>{l}</option>)}</TeklySelect></div>
            <div><label htmlFor="nc-phone" className="block text-xs font-medium text-ink-secondary mb-1">Phone number</label>
              <input id="nc-phone" type="tel" autoFocus value={newChat.phone} onChange={(e) => setNewChat({ ...newChat, phone: e.target.value })} className={`${fieldCls} w-full`} placeholder="Include the country code" /></div>
            <div><label htmlFor="nc-name" className="block text-xs font-medium text-ink-secondary mb-1">Name (optional)</label>
              <input id="nc-name" value={newChat.name} onChange={(e) => setNewChat({ ...newChat, name: e.target.value })} className={`${fieldCls} w-full`} /></div>
            <p className="text-2xs text-ink-tertiary">If the number belongs to a customer, the chat is linked to them.</p>
            <div className="flex items-center gap-2 pt-1">
              <button type="submit" disabled={newChat.busy} className={buttonClass("primary", "md")}>{newChat.busy ? "Starting…" : "Start chat"}</button>
              <button type="button" onClick={() => setNewChat(null)} disabled={newChat.busy} className={buttonClass("ghost", "md")}>Cancel</button>
            </div>
          </form>
        </div>
      )}
      {toast && <div role="status" className="fixed bottom-6 left-1/2 -translate-x-1/2 bg-ink-primary text-white text-xs font-semibold px-4 py-2.5 rounded-xl shadow-menu z-[70]">{toast}</div>}
    </Shell>
  );
}
