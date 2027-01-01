// One inquiry: edit its details, see its activity (automatic entries + comments), and move it
// along — start, mark lost, reopen, or convert it to a job or an estimate.
import { useEffect, useState } from "react";
import { M } from "../../components/Shell";
import { api } from "../../api/client";
import { useMe } from "../../context/Me";
import InquiryFields from "./InquiryFields";
import SourceField from "../../components/SourceField";
import { callsLabel, changes, convertInquiry, channelLabel, fmt, sla, type FeedItem, type Lead, type LeadType } from "./inquiries";
import ControlButton, { controlClass } from "../../components/ControlButton";
import { useMedia } from "../../hooks/useMedia";
import FloatingMenu from "../../components/FloatingMenu";
import { stagePill } from "./PipelineBoard";
import Drawer from "../../components/Drawer";

export function Timeline({ leadId, className = "" }: { leadId: string; className?: string }) {
  const [items, setItems] = useState<FeedItem[] | null>(null);
  const [text, setText] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const load = () => api.get<{ items: FeedItem[] }>(`/feed/lead/${leadId}`).then((r) => setItems(r.items || [])).catch((e) => { setItems([]); setErr(e.message); });
  useEffect(() => { setItems(null); load(); /* eslint-disable-next-line */ }, [leadId]);
  async function add() {
    if (!text.trim()) return;
    try { await api.post(`/feed/lead/${leadId}`, { item_type: "comment", body: text.trim(), visibility: "private" }); setText(""); setErr(null); load(); }
    catch (e: any) { setErr(e.message); }
  }
  return (
    <section aria-label="Activity" className={className}>
      <h3 className="text-base font-semibold leading-8 text-ink-primary">Activity</h3>
      <form className="mt-3" onSubmit={(e) => { e.preventDefault(); add(); }}>
        <label htmlFor="inq-comment" className="sr-only">Add a note</label>
        <textarea id="inq-comment" value={text} onChange={(e) => setText(e.target.value)} rows={2} placeholder="Called back, no answer"
          onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); add(); } }}
          className="block w-full resize-none rounded-lg border-0 bg-white px-3.5 py-2.5 text-sm text-ink-primary shadow-control outline-none focus:ring-2 focus:ring-primary" />
        <ControlButton type="submit" className="mt-2.5 max-sm:h-11" disabled={!text.trim()}>Add note</ControlButton>
      </form>
      {err && <p role="alert" className="mt-3 text-label text-rose-700">{err}</p>}
      {!items && <p className="mt-5 text-label text-ink-tertiary">Loading…</p>}
      {items?.length === 0 && !err && <p className="mt-5 text-sm text-ink-secondary">Nothing has happened on this inquiry yet.</p>}
      <ol className="mt-6 flex flex-col gap-5">
        {items?.map((i) => (
          <li key={i.id}>
            <p className={`whitespace-pre-line break-words ${i.item_type === "system" ? "text-label text-ink-secondary" : "text-md text-ink-primary"}`}>{i.body}</p>
            <p className="mt-0.5 text-xs text-ink-tertiary">{i.item_type === "system" ? "Automatic" : i.author_name || "Staff"}, {fmt(i.created_at)}</p>
          </li>
        ))}
      </ol>
    </section>
  );
}

const STAGE: Record<string, string> = { new: "New", in_progress: "In progress", won: "Won", lost: "Lost" };
const MENU = "flex h-[34px] w-full items-center rounded-md px-2.5 text-left text-sm font-medium text-ink-primary outline-none hover:bg-slate-50 focus:bg-slate-50 max-sm:h-11";

export default function InquiryDrawer({ lead, types, onClose, onChanged, onOpenOrder }: {
  lead: Lead; types: LeadType[]; onClose: () => void; onChanged: (l: Lead | null, msg: string) => void; onOpenOrder: (id: string) => void;
}) {
  const wide = useMedia("(min-width: 1024px)");   // room for the Activity beside the form; below it, it follows the form
  // Changing an inquiry needs "Create work orders", making an estimate from it "Create estimates" (the server's rules).
  const { can } = useMe();
  const edit = can("can_create_tickets"), estimate = can("can_create_estimates");
  const [form, setForm] = useState<Lead>(lead);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [menu, setMenu] = useState(false);
  const [tick, setTick] = useState(0);
  useEffect(() => { setForm(lead); setErr(null); }, [lead]);
  const diff = changes(lead, form);
  const dirty = Object.keys(diff).length > 0;
  const s = sla(lead);
  const calls = callsLabel(lead);
  const closed = !!lead.converted_order_id;

  async function run(fn: () => Promise<any>, msg: string | ((r: any) => string)) {
    setBusy(true); setErr(null); setMenu(false);
    try { const r = await fn(); onChanged(r?.id ? r : null, typeof msg === "string" ? msg : msg(r)); setTick((t) => t + 1); }
    catch (e: any) { setErr(e.message); }
    finally { setBusy(false); }
  }
  const save = () => run(() => api.patch<Lead>(`/leads/${lead.id}`, diff), "Saved");
  const move = (status: string, msg: string) => run(() => api.patch<Lead>(`/leads/${lead.id}`, { ...diff, status }), msg)   /* with anything typed and not saved yet */;
  const convert = (estimate: boolean) => run(async () => {
    if (dirty) await api.patch(`/leads/${lead.id}`, diff);
    return convertInquiry(lead.id, estimate);
  }, (r) => `${estimate ? "Estimate" : "Work order"} ${r.order_number} created`);

  const big = "max-sm:h-11";
  const facts = [channelLabel(lead.source), lead.lead_type, `logged ${fmt(lead.created_at)}`].filter(Boolean).join(", ");
  return (
    <Drawer title={lead.name || "Inquiry"} label={`Inquiry from ${lead.name || "a customer"}`} onClose={onClose} size="form" z={50}
      sub={<span className="flex flex-wrap items-center gap-x-2.5 gap-y-1">{stagePill(lead.status || "new", STAGE[lead.status || "new"] || "New")}<span>{facts}</span></span>}
      aside={wide ? <aside className="side-panel w-[340px] shrink-0 overflow-y-auto border-l border-hairline px-6 pb-6 pt-[23px]"><Timeline key={tick} leadId={lead.id} /></aside> : undefined}
      footer={closed || !(edit || (estimate && lead.status !== "lost")) ? undefined : <>
        {err && <p role="alert" className="w-full text-sm text-rose-700">{err}</p>}
        {lead.status === "lost" ? (
          <ControlButton variant="main" className={big} onClick={() => move("new", "Reopened")} disabled={busy}>Reopen</ControlButton>
        ) : !edit ? (
          <ControlButton variant="main" className={big} onClick={() => convert(true)} disabled={busy}>Create estimate</ControlButton>
        ) : (
          <>
            <div className="flex">
              <ControlButton variant="main" className={`${big} ${estimate ? "rounded-r-none" : ""}`} onClick={() => convert(false)} disabled={busy}>Create work order</ControlButton>
              {estimate && <button type="button" data-inquiry-create aria-label="More ways to create" aria-haspopup="menu" aria-expanded={menu} onClick={() => setMenu((v) => !v)} disabled={busy}
                className={controlClass("main", false, `${big} rounded-l-none border-l border-white/25 !px-2`)}><M n="expand_more" c="text-base" /></button>}
            </div>
            {menu && (
              <FloatingMenu anchorSel="[data-inquiry-create]" onClose={() => setMenu(false)} width={192} align="end" label="More ways to create">
                <button type="button" onClick={() => convert(false)} className={MENU}>Create work order</button>
                <button type="button" onClick={() => convert(true)} className={MENU}>Create estimate</button>
              </FloatingMenu>
            )}
            {lead.status === "new" && <ControlButton className={big} onClick={() => move("in_progress", "Moved to In progress")} disabled={busy}>Start</ControlButton>}
            <ControlButton className={`${big} ml-auto !text-rose-700`} onClick={() => move("lost", "Marked lost")} disabled={busy}>Mark lost</ControlButton>
          </>
        )}
      </>}>
      {(s || calls) && (
        <p className="mb-4 flex flex-wrap gap-x-5 gap-y-1 text-sm">
          {s && <span className={`font-medium ${s.label === "Overdue" ? "text-rose-700" : "text-amber-800"}`}>{s.label === "Overdue" ? "Reply overdue" : `Reply within ${s.label.replace(" left", "")}`}<span className="font-normal text-ink-tertiary"> by {fmt(lead.sla_due_at)}</span></span>}
          {calls && <span className="font-medium text-rose-700">{calls}{lead.last_call_at && <span className="font-normal text-ink-tertiary"> last {fmt(lead.last_call_at)}</span>}</span>}
        </p>
      )}
      {closed && (
        <p className="mb-4 flex flex-wrap items-center gap-3 text-sm text-ink-primary">Converted to {lead.converted_order_number}
          <button type="button" onClick={() => onOpenOrder(lead.converted_order_id!)} className="hit44 font-medium text-primary hover:underline">Open work order</button></p>
      )}
      <fieldset disabled={!edit} className="contents"><InquiryFields value={form} onChange={setForm} types={types} creating={false} /></fieldset>
      <div className="border-t border-hairline py-4"><SourceField entity="lead" id={lead.id} value={lead.marketing} onSaved={(m) => { if (!dirty) onChanged({ ...lead, marketing: m }, "Source updated"); }} /></div>
      {dirty && !closed && (
        <div className="flex items-center gap-2.5 pb-4">
          <ControlButton variant="main" className={big} onClick={save} disabled={busy}>Save changes</ControlButton>
          <ControlButton className={big} onClick={() => setForm(lead)}>Undo changes</ControlButton>
        </div>
      )}
      {err && closed && <p role="alert" className="pb-4 text-sm text-rose-700">{err}</p>}
      {!wide && <div className="side-panel -mx-7 -mb-6 border-t border-hairline px-7 py-5 max-sm:-mx-4 max-sm:px-4"><Timeline key={tick} leadId={lead.id} /></div>}
    </Drawer>
  );
}
