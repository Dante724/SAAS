import SkeletonRows from "../../components/SkeletonRows";
import TeklySelect from "../../components/TeklySelect";
import { humanize } from "../../lib/humanize";
import { safeHttpsUrl } from "../../lib/safeHtml";
import { useEffect, useState } from "react";
import Shell, { M } from "../../components/Shell";
import Tabs from "../../components/Tabs";
import { api } from "../../api/client";
import { fmtServerTime } from "../../lib/serverTime";
import Pager from "../../components/Pager";
import { confirmDialog, alertDialog } from "../../lib/dialog";
import { Link } from "react-router-dom";
import { Avatar } from "../orders/look";
import { PhoneIncoming, PhoneOutgoing } from "lucide-react";
import { buttonClass } from "../../components/Button";
import Dialog from "../../components/Dialog";
import { Field } from "../../components/Field";
import { Badge, type BadgeTone } from "../../components/Card";
import { theadRowClass } from "../../components/Table";
import { useMe } from "../../context/Me";

// Marketing: campaigns (SMS/email blasts by segment) + call log — legacy /comms surface.
const CHANNEL: Record<string, string> = { sms: "SMS", email: "Email" };
const SEGMENT: Record<string, string> = { all: "All customers", loyalty: "Loyalty members", lapsed: "Lapsed customers" };
const MISSED = ["missed", "no-answer", "no_answer", "failed", "busy", "canceled"];
const d = (iso?: string) => fmtServerTime(iso) || "—";

export default function MarketingHub() {
  // Campaigns are written and sent with "Run marketing campaigns" (the server's rule, owner 24 Dec
  // 2026): without it the list shows, the buttons don't.
  const { can } = useMe();
  const manage = can("can_manage_campaigns");
  const [tab, setTab] = useState<"campaigns" | "calls">("campaigns");
  const [camps, setCamps] = useState<any[] | null>(null);
  const [calls, setCalls] = useState<any[] | null>(null);
  const [draft, setDraft] = useState<any | null>(null);
  const [busy, setBusy] = useState(false);
  const [toast, setToast] = useState("");
  const flash = (m: string) => { setToast(m); setTimeout(() => setToast(""), 2200); };
  function loadCamps() { api.get<any>("/comms/campaigns").then((r) => setCamps(r.items || [])).catch(() => setCamps([])); }
  function loadCalls() { api.get<any>("/comms/calls").then((r) => setCalls(r.items || [])).catch(() => setCalls([])); }
  useEffect(() => { loadCamps(); }, []);
  useEffect(() => { if (tab === "calls" && !calls) loadCalls(); }, [tab]);

  async function saveCampaign() {
    if (!draft?.name?.trim()) return; setBusy(true);
    try { await api.post("/comms/campaigns", { name: draft.name, channel: draft.channel || "sms", subject: draft.subject || null, body: draft.body || "", segment: draft.segment || "all" }); setDraft(null); loadCamps(); flash("Campaign saved"); }
    catch (e: any) { await alertDialog(e.message || "Save failed"); } finally { setBusy(false); }
  }
  async function send(c: any) {
    if (!(await confirmDialog(`Send "${c.name}" to the ${c.segment} segment via ${c.channel}?`))) return;
    setBusy(true);
    try { const r = await api.post<any>(`/comms/campaigns/${c.id}/send`, {}); loadCamps(); flash(`Sent to ${r.recipients ?? 0} recipient(s)`); }
    catch (e: any) { await alertDialog(e.message || "Send failed"); } finally { setBusy(false); }
  }
  const pill = (s: string): BadgeTone => s === "sent" ? "success" : "warning";
  const inp = "w-full bg-white border border-slate-200 rounded-lg text-sm px-3 py-2 text-ink-primary outline-none focus:border-primary focus:ring-2 focus:ring-primary/10";
  // Pagination — one shared page (campaigns/calls tabs never show at once).
  const MK_PAGE = 50;
  const [mkPage, setMkPage] = useState(1);
  useEffect(() => { setMkPage(1); }, [tab]);
  const campPages = Math.max(1, Math.ceil((camps?.length ?? 0) / MK_PAGE));
  const pageCamps = (camps || []).slice((Math.min(mkPage, campPages) - 1) * MK_PAGE, Math.min(mkPage, campPages) * MK_PAGE);
  const callPages = Math.max(1, Math.ceil((calls?.length ?? 0) / MK_PAGE));
  const pageCalls = (calls || []).slice((Math.min(mkPage, callPages) - 1) * MK_PAGE, Math.min(mkPage, callPages) * MK_PAGE);

  return (
    <Shell title="Marketing">
      <Tabs label="Marketing sections" className="px-4 md:px-6 pt-3 flex-shrink-0" value={tab} onChange={setTab}
        tabs={([["campaigns", "Campaigns"], ["calls", "Call log"]] as [typeof tab, string][]).map(([id, label]) => ({ id, label }))} />

      <div className="flex-1 overflow-y-auto px-4 md:px-6 py-5">
        {tab === "campaigns" && (
          <div className="space-y-3">
            {manage && <div className="flex"><button aria-label="New campaign" onClick={() => setDraft({ channel: "sms", segment: "all" })} className={buttonClass("primary", "md")}><M n="add" c="text-sm" />Campaign</button></div>}
            <div className="bg-white rounded-2xl border border-slate-200/90 shadow-clay-card overflow-hidden">
              <div className="overflow-x-auto">
              <table className="w-full min-w-[640px] text-left text-xs">
                <thead><tr className={theadRowClass}><th className="py-3 px-4">Name</th><th className="py-3 px-4">Channel</th><th className="py-3 px-4">Segment</th><th className="py-3 px-4">Status</th><th className="py-3 px-4 text-right">Recipients</th>{manage && <th className="py-3 px-4 text-right">Action</th>}</tr></thead>
                <tbody className="divide-y divide-slate-100">
                  {!camps && <SkeletonRows cols={manage ? 6 : 5} />}
                  {camps?.length === 0 && <tr><td colSpan={manage ? 6 : 5} className="py-10 px-4 text-center text-xs text-ink-secondary">{manage ? "No campaigns yet. Write one SMS or email and send it to a group of customers." : "No campaigns yet."}</td></tr>}
                  {pageCamps.map((c) => (
                    <tr key={c.id} className="hover:bg-slate-50 text-ink-secondary">
                      <td className="py-2.5 px-4 font-semibold text-ink-primary">{c.name}</td>
                      <td className="py-2.5 px-4">{CHANNEL[c.channel] || humanize(c.channel)}</td>
                      <td className="py-2.5 px-4">{SEGMENT[c.segment] || humanize(c.segment)}</td>
                      <td className="py-2.5 px-4"><Badge tone={pill(c.status)} size="sm">{humanize(c.status)}</Badge>{c.sent_at ? <span className="block text-xs text-ink-tertiary">{d(c.sent_at)}</span> : null}</td>
                      <td className="py-2.5 px-4 text-right tabular-nums">{c.recipients ?? "—"}</td>
                      {manage && <td className="py-2.5 px-4 text-right">{c.status !== "sent" && <button onClick={() => send(c)} disabled={busy} className="hit44 px-3 min-h-8 py-1 rounded-xl bg-primary text-white text-xs font-semibold hover:bg-primary-container disabled:opacity-50">Send</button>}</td>}
                    </tr>
                  ))}
                </tbody>
              </table>
              </div>
              {camps && camps.length > 0 && <Pager total={camps.length} page={Math.min(mkPage, campPages)} pageSize={MK_PAGE} onPage={setMkPage} noun="campaigns" />}
            </div>
          </div>
        )}

        {tab === "calls" && (
          <div className="bg-white rounded-2xl border border-slate-200/90 shadow-clay-card overflow-hidden">
            <div className="overflow-x-auto">
            <table className="w-full min-w-[760px] text-left text-xs">
              <thead><tr className={theadRowClass}><th className="py-3 px-4">When</th><th className="py-3 px-4">Direction</th><th className="py-3 px-4">Contact</th><th className="py-3 px-4">Status</th><th className="py-3 px-4 text-right">Duration</th><th className="py-3 px-4">Recording</th></tr></thead>
              <tbody className="divide-y divide-slate-100 text-ink-secondary">
                {!calls && <SkeletonRows cols={6} />}
                {calls?.length === 0 && (
                  <tr><td colSpan={6} className="py-10 px-4 text-center">
                    <p className="text-xs text-ink-secondary">No calls yet. Connect a phone line and every call in and out is logged here.</p>
                    <Link to="/settings?section=integrations" className="inline-block mt-2 text-xs font-semibold text-primary hover:underline">Set up Calls &amp; telephony</Link>
                  </td></tr>
                )}
                {pageCalls.map((c) => {
                  const inbound = c.direction === "inbound";
                  // The customer's number is the caller on inbound calls and the callee on outbound ones.
                  const theirs = (inbound ? c.from : c.to) || c.from || c.to;
                  const name = c.client_name || c.client?.name || "";
                  const other = inbound ? c.to : c.from;
                  const sub = [name ? theirs : null, other ? `${inbound ? "to" : "from"} ${other}` : null].filter(Boolean).join(" · ");
                  const missed = inbound && MISSED.includes(String(c.status || "").toLowerCase());
                  return (
                    <tr key={c.id} className="hover:bg-slate-50">
                      <td className="py-2.5 px-4 text-ink-tertiary whitespace-nowrap tabular-nums">{d(c.created_at)}</td>
                      <td className="py-2.5 px-4 text-ink-tertiary whitespace-nowrap"><span className="inline-flex items-center gap-1">{inbound ? <PhoneIncoming size={14} strokeWidth={2} aria-hidden /> : <PhoneOutgoing size={14} strokeWidth={2} aria-hidden />}{inbound ? "Inbound" : c.direction ? "Outbound" : "—"}</span></td>
                      <td className="py-2.5 px-4">
                        <div className="flex items-center gap-2.5">
                          <Avatar name={name} size={28} />
                          <div className="min-w-0">
                            <div className="text-sm font-medium text-ink-primary truncate">{name || theirs || "Unknown number"}</div>
                            {sub && <div className="text-xs text-ink-tertiary tabular-nums whitespace-nowrap">{sub}</div>}
                          </div>
                        </div>
                      </td>
                      <td className={`py-2.5 px-4 ${missed ? "text-rose-600 font-medium" : ""}`}>{humanize(c.status)}</td>
                      <td className="py-2.5 px-4 text-right tabular-nums">{c.duration_s != null ? `${Math.floor(c.duration_s / 60)}:${String(c.duration_s % 60).padStart(2, "0")}` : "—"}</td>
                      <td className="py-2.5 px-4">{safeHttpsUrl(c.recording_url) ? <a href={safeHttpsUrl(c.recording_url)!} target="_blank" rel="noreferrer noopener" className="inline-flex items-center gap-1 text-primary font-semibold hover:underline"><M n="play_arrow" c="text-sm" />Play</a> : "—"}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
            </div>
            {calls && calls.length > 0 && <Pager total={calls.length} page={Math.min(mkPage, callPages)} pageSize={MK_PAGE} onPage={setMkPage} noun="calls" />}
          </div>
        )}
      </div>

      {draft && (
        <Dialog title="New campaign" onClose={() => setDraft(null)}
          footer={<><button onClick={saveCampaign} disabled={busy || !draft.name?.trim()} className={buttonClass("primary", "md")}>Save draft</button><button onClick={() => setDraft(null)} className="hit44 px-4 min-h-9 py-1 rounded-xl border border-slate-200 bg-white text-ink-primary text-xs font-semibold hover:bg-slate-50">Cancel</button></>}>
              <Field label="Campaign name" htmlFor="camp-name"><input id="camp-name" value={draft.name || ""} onChange={(e) => setDraft({ ...draft, name: e.target.value })} placeholder="Spring screen repair offer" className={inp} /></Field>
              <div className="grid grid-cols-2 gap-2">
                <Field label="Channel" htmlFor="camp-channel"><TeklySelect id="camp-channel" value={draft.channel} onChange={(e) => setDraft({ ...draft, channel: e.target.value })} className={inp}><option value="sms">SMS</option><option value="email">Email</option></TeklySelect></Field>
                <Field label="Send to" htmlFor="camp-segment"><TeklySelect id="camp-segment" value={draft.segment} onChange={(e) => setDraft({ ...draft, segment: e.target.value })} className={inp}><option value="all">All customers</option><option value="loyalty">Loyalty members</option><option value="lapsed">Lapsed customers</option></TeklySelect></Field>
              </div>
              {draft.channel === "email" && <Field label="Email subject" htmlFor="camp-subject"><input id="camp-subject" value={draft.subject || ""} onChange={(e) => setDraft({ ...draft, subject: e.target.value })} className={inp} /></Field>}
              <Field label="Message" htmlFor="camp-body"><textarea id="camp-body" value={draft.body || ""} onChange={(e) => setDraft({ ...draft, body: e.target.value })} className={`${inp} h-24 resize-none`} /></Field>
        </Dialog>
      )}
      {toast && <div className="fixed bottom-6 left-1/2 -translate-x-1/2 bg-ink-primary text-white text-xs font-semibold px-4 py-2.5 rounded-xl shadow-menu z-[70]">{toast}</div>}
    </Shell>
  );
}
