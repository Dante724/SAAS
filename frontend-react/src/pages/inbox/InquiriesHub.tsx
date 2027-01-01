import { useMoves } from "../../lib/moves";
import { loadFailed } from "../../lib/notice";
import { useEffect, useState, useRef } from "react";
import { useNavigate } from "react-router-dom";
import Shell, { M } from "../../components/Shell";
import EmptyState from "../../components/EmptyState";
import { api } from "../../api/client";
import Pager from "../../components/Pager";
import DataTable, { useColumnPrefs, type ColumnDef } from "../../components/DataTable";
import InquiryDrawer from "./InquiryDrawer";
import InquiryFields from "./InquiryFields";
import WalkinsView from "./WalkinsView";
import { callsLabel, channelLabel, convertInquiry, deviceLine, newIdempotencyKey, nextStages, sla, SRC_ICON, type Column, type Lead, type LeadType } from "./inquiries";
import ControlButton, { controlClass } from "../../components/ControlButton";
import ViewSwitch from "../../components/ViewSwitch";
import PipelineBoard, { stagePill } from "./PipelineBoard";
import { useMe } from "../../context/Me";
import Drawer from "../../components/Drawer";
import Dialog from "../../components/Dialog";
import { Badge } from "../../components/Card";
import { TableCount, useClientSort } from "../../components/Table";
import { useAssets } from "../../hooks/useAssets";

const STATUS_LABEL: Record<string, string> = { new: "New", in_progress: "In progress", won: "Won", lost: "Lost" };
const blank = (): Lead & { sla_minutes?: number } => ({ id: "", name: "", phone: "", email: "", source: "phone", inquiry: "", sla_minutes: 60, custom_data: {} });

export function TypesManager({ types, onClose, onChanged }: { types: LeadType[]; onClose: () => void; onChanged: () => void }) {
  const [name, setName] = useState("");
  const [mins, setMins] = useState("60");
  const [err, setErr] = useState<string | null>(null);
  const act = async (fn: () => Promise<any>) => { try { setErr(null); await fn(); onChanged(); } catch (e: any) { setErr(e.message); } };
  return (
    <Dialog title="Inquiry types" onClose={onClose}>
      <div className="space-y-4 text-xs">
        <p className="text-ink-tertiary">Each type has its own respond-by time, for example Repair in 30 minutes or Sale in 2 hours.</p>
        <ul className="divide-y divide-slate-100 border border-slate-200 rounded-xl">
          {types.length === 0 && <li className="px-3"><EmptyState size="inline" title="No types yet." /></li>}
          {types.map((t) => (
            <li key={t.id} className={`p-3 flex items-center gap-3 ${t.active ? "" : "opacity-60"}`}>
              <span className="flex-1 font-semibold text-ink-primary">{t.name}{!t.active && " (archived)"}</span>
              <span className="text-ink-tertiary tabular-nums">{t.sla_minutes} min</span>
              {t.active
                ? <button onClick={() => act(() => api.del(`/leads/types/${t.id}`))} className="text-rose-600 font-semibold hover:underline">Remove</button>
                : <button onClick={() => act(() => api.patch(`/leads/types/${t.id}`, { active: true }))} className="text-primary font-semibold hover:underline">Restore</button>}
            </li>
          ))}
        </ul>
        <div className="flex items-end gap-2">
          <div className="flex-1"><label htmlFor="type-name" className="block font-semibold text-ink-secondary mb-1">New type</label><input id="type-name" value={name} onChange={(e) => setName(e.target.value)} placeholder="Repair" className="glass-input h-9 w-full rounded-xl px-3 text-sm" /></div>
          <div className="w-28"><label htmlFor="type-mins" className="block font-semibold text-ink-secondary mb-1">Respond within (min)</label><input id="type-mins" type="number" min={1} value={mins} onChange={(e) => setMins(e.target.value)} className="glass-input h-9 w-full rounded-xl px-3 text-sm font-mono" /></div>
          <button disabled={!name.trim()} onClick={() => act(async () => { await api.post("/leads/types", { name: name.trim(), sla_minutes: Number(mins) || 60 }); setName(""); })}
            className="hit44 h-9 px-4 rounded-xl bg-primary text-white text-xs font-semibold disabled:opacity-40">Add</button>
        </div>
        {err && <p role="alert" className="text-rose-600 font-semibold">{err}</p>}
      </div>
    </Dialog>
  );
}

export default function InquiriesHub() {
  const assets = useAssets();
  const { can } = useMe();
  const rights = { edit: can("can_create_tickets"), estimate: can("can_create_estimates") };
  const navigate = useNavigate();
  const [cols, setCols] = useState<Column[] | null>(null);
  const [types, setTypes] = useState<LeadType[]>([]);
  // ?view=walkins opens the self check-in queue (the staff alert links here).
  const [view, setView] = useState<"board" | "list" | "walkins">(() => (new URLSearchParams(window.location.search).get("view") === "walkins" ? "walkins" : "board"));
  const [sel, setSel] = useState<Lead | null>(null);
  const [create, setCreate] = useState(false);
  const [showTypes, setShowTypes] = useState(false);
  const [cf, setCf] = useState(blank);
  const [idem, setIdem] = useState(newIdempotencyKey);
  const [saving, setSaving] = useState(false);
  const [createErr, setCreateErr] = useState<string | null>(null);
  const [toast, setToast] = useState<string | null>(null);
  const flash = (m: string) => { setToast(m); setTimeout(() => setToast(null), m.startsWith("Couldn't") ? 5000 : 2600); };

  const moves = useMoves<Lead>();
  const asked = useRef(0);
  function load() {
    const n = ++asked.current;
    api.get<{ columns: Column[] }>("/leads/board")
      // a late reply, or one from before a move that is still being saved, would undo what is on screen
      .then((r) => { if (n === asked.current && !moves.busy()) setCols(r.columns || []); })
      .catch((e) => { setCols((cur) => cur || []); if (n === asked.current) loadFailed("the inquiries")(e); });
  }
  const loadTypes = () => api.get<{ items: LeadType[] }>("/leads/types").then((r) => setTypes(r.items || [])).catch(() => setTypes([]));
  useEffect(() => { load(); loadTypes(); }, []);
  // A missed-call alert links here with ?lead=<id>
  useEffect(() => {
    const id = new URLSearchParams(window.location.search).get("lead");
    if (id) api.get<Lead>(`/leads/${id}`).then(setSel).catch(() => flash("That inquiry isn't available"));
  }, []);

  // Moving an inquiry to another stage: drag its card, or pick the stage from the card's menu.
  const [winning, setWinning] = useState<Lead | null>(null);     // dropped on Won: work order or estimate?
  const [winBusy, setWinBusy] = useState(false);
  const [winErr, setWinErr] = useState<string | null>(null);
  const place = (l: Lead) => setCols((cur) => cur && cur.map((c) => {
    const rest = c.cards.filter((x) => x.id !== l.id);
    if (c.key !== l.status) return { ...c, cards: rest };
    return { ...c, cards: [...rest, l].sort((a, b) => (b.created_at || "").localeCompare(a.created_at || "")) };
  }));
  function moveTo(l: Lead, key: string) {
    if (key === (l.status || "new")) return;
    if (!nextStages(l, rights).includes(key)) {
      flash(l.converted_order_id ? "This inquiry already has its work order" : key === "won" && l.status === "lost" ? "Reopen it first: move it to New or In progress" : "You can't move this inquiry there");
      return;
    }
    if (key === "won") { setWinErr(null); setWinning(l); return; }
    place({ ...l, status: key });
    moves.run(l, () => api.patch<Lead>(`/leads/${l.id}`, { status: key }), (saved, err) => {
      place(saved);
      flash(err ? `Couldn't move it: ${err.message}` : `Moved to ${STATUS_LABEL[key]}`);
      load();
    });
  }
  async function win(estimate: boolean) {
    if (!winning) return;
    setWinBusy(true); setWinErr(null);
    try {
      const r = await convertInquiry(winning.id, estimate);
      setWinning(null); flash(`${estimate ? "Estimate" : "Work order"} ${r.order_number || ""} created`); load();
    } catch (e: any) { setWinErr(e.message); }
    finally { setWinBusy(false); }
  }

  async function createLead() {
    if (!(cf.name || "").trim()) { setCreateErr("Enter the customer's name"); return; }
    setSaving(true); setCreateErr(null);
    try {
      await api.post("/leads", { name: cf.name!.trim(), phone: cf.phone || null, email: cf.email || null, source: cf.source,
        inquiry: cf.inquiry || null, sla_minutes: Number(cf.sla_minutes) || 60, lead_type_id: cf.lead_type_id || null,
        device_brand: cf.device_brand || null, device_model: cf.device_model || null, serial: cf.serial || null,
        custom_data: cf.custom_data || {}, idempotency_key: idem });
      setCreate(false); setCf(blank()); setIdem(newIdempotencyKey()); load(); flash("Inquiry logged");
    } catch (e: any) { setCreateErr(e.message); }    // keep the key: a retry can't create a second one
    finally { setSaving(false); }
  }
  const openNew = () => { setCreate(true); setCreateErr(null); };
  const openOrder = (id: string) => navigate(`/orders?open=${encodeURIComponent(id)}`);
  const LEAD_PAGE = 50;
  const [leadPage, setLeadPage] = useState(1);
  useEffect(() => { setLeadPage(1); }, [view]);
  const allLeads = (cols || []).flatMap((c) => c.cards);
  const leadPages = Math.max(1, Math.ceil(allLeads.length / LEAD_PAGE));

  const EmptyLeads = () => (
    <EmptyState size="section" icon={<M n="inbox" c="text-lg" />} title="No inquiries yet"
      body="Missed calls show up here on their own. Create a work order from one to start the job."
      action={rights.edit && <ControlButton variant="main" aria-label="New inquiry" onClick={openNew} icon={<M n="add" c="text-base" />}>Inquiry</ControlButton>} />
  );
  const Chips = ({ l }: { l: Lead }) => {
    const s = sla(l); const calls = callsLabel(l);
    return <>
      {calls && <Badge tone="danger" size="sm" className="gap-0.5"><M n="phone_missed" c="text-[12px]" />{(l.call_count || 0) > 1 ? l.call_count : ""}</Badge>}
      {s && <Badge tone={s.label === "Overdue" ? "danger" : "warning"} size="sm">{s.label}</Badge>}
    </>;
  };
  const leadColDefs: ColumnDef<Lead>[] = [
    { key: "name", label: "Inquiry", sortField: "name", width: 180, render: (l) => <><span className="font-semibold text-ink-primary">{l.name || "Inquiry"}</span>{l.lead_type && <span className="block text-xs font-semibold text-ink-tertiary">{l.lead_type}</span>}</> },
    { key: "channel", label: "Channel", width: 110, render: (l) => <span className="inline-flex items-center gap-1.5"><M n={SRC_ICON[l.source || "other"] || "help"} c="text-xs text-primary" />{channelLabel(l.source)}</span> },
    ...(!assets ? [] : [{ key: "device", label: "Device", width: 150, render: (l: Lead) => deviceLine(l) || "—" }]),
    { key: "message", label: "Message", width: 240, render: (l) => <span className="text-ink-tertiary truncate block">{l.inquiry || "—"}</span> },
    { key: "status", label: "Status", width: 110, render: (l) => stagePill(l.status || "new", STATUS_LABEL[l.status || "new"] || "New") },
    { key: "sla", label: "Respond by", width: 120, render: (l) => <span className="flex items-center gap-1"><Chips l={l} />{!sla(l) && !callsLabel(l) && "—"}</span> },
    { key: "result", label: "Result", width: 110, render: (l) => l.converted_order_number ? <span className="text-primary font-semibold">{l.converted_order_number}</span> : "—" },
  ];
  const leadSort = useClientSort<Lead>();
  const leadColPrefs = useColumnPrefs("inquiries-list", leadColDefs);
  const sortedLeads = leadSort.sorted(allLeads, (row, field) => row[field as keyof Lead]);
  const pageLeads = sortedLeads.slice((Math.min(leadPage, leadPages) - 1) * LEAD_PAGE, Math.min(leadPage, leadPages) * LEAD_PAGE);

  return (
    <Shell title="Inquiries">
      <div className="flex-1 overflow-hidden flex flex-col">
        <div className="flex shrink-0 flex-wrap items-center gap-2.5 px-6 pb-3.5 pt-4 max-sm:px-4">
          {rights.edit && <ControlButton variant="main" aria-label="New inquiry" onClick={openNew} icon={<M n="add" c="text-base" />} className="max-sm:h-11">Inquiry</ControlButton>}
          <div className="max-sm:order-last max-sm:w-full"><ViewSwitch label="View" value={view} onChange={setView} views={[{ id: "board", label: "Pipeline", icon: "view_kanban" }, { id: "list", label: "List", icon: "table_rows" }, { id: "walkins", label: "Walk-ins", icon: "how_to_reg" }]} /></div>
          {can("can_manage_settings") && <button type="button" onClick={() => setShowTypes(true)} className={controlClass("plain", false, "max-sm:ml-auto max-sm:h-11")}><M n="label" c="text-base text-ink-tertiary" />Types</button>}
        </div>

        {view === "walkins" && <WalkinsView />}

        {view === "list" && (
          <div className="flex-1 overflow-y-auto px-6 pb-6 pt-0.5 max-sm:px-4">
            <div className="overflow-hidden rounded-lg bg-white shadow-control">
              <DataTable<Lead>
                columns={leadColPrefs.columns}
                columnWidths={leadColPrefs.columnWidths}
                onResize={leadColPrefs.onResize}
                onReorder={leadColPrefs.onReorder}
                allColumns={leadColPrefs.allColumns}
                hidden={leadColPrefs.hidden}
                onToggleColumn={leadColPrefs.toggleColumn}
                rows={pageLeads}
                rowKey={(l) => l.id}
                sort={leadSort.sort}
                onSort={leadSort.onSort}
                loading={!cols}
                onRowClick={(l) => setSel(l)}
                emptyState={<EmptyLeads />}
              />
              {cols && <TableCount total={allLeads.length} noun="inquiries" />}
              {cols && allLeads.length > 0 && <Pager total={allLeads.length} page={Math.min(leadPage, leadPages)} pageSize={LEAD_PAGE} onPage={setLeadPage} noun="inquiries" />}
            </div>
          </div>
        )}

        {view === "board" && (
          <div className="flex-1 overflow-x-auto overflow-y-hidden px-6 pb-6 pt-0.5 max-sm:px-4">
            {!cols && <p className="text-label text-ink-tertiary">Loading…</p>}
            {cols && allLeads.length === 0 && <EmptyLeads />}
            {cols && allLeads.length > 0 && <PipelineBoard cols={cols} rights={rights} onOpen={setSel} onMove={moveTo} />}
          </div>
        )}
      </div>

      {winning && (
        <Dialog title={`Win ${winning.name || "this inquiry"}`} sub="Winning an inquiry creates its job. What should it be?" size="form" onClose={() => setWinning(null)} closeDisabled={winBusy}
          footer={<>
            {rights.edit && <button onClick={() => win(false)} disabled={winBusy} className={controlClass("main")}>Create work order</button>}
            {rights.estimate && <button onClick={() => win(true)} disabled={winBusy} className={controlClass(rights.edit ? "plain" : "main")}>Create estimate</button>}
            <button onClick={() => setWinning(null)} disabled={winBusy} className={controlClass("plain")}>Cancel</button>
          </>}>
          {winErr && <p role="alert" className="text-xs font-semibold text-rose-700">{winErr}</p>}
        </Dialog>
      )}

      {sel && <InquiryDrawer lead={sel} types={types} onClose={() => setSel(null)} onOpenOrder={openOrder}
        onChanged={(l, msg) => { flash(msg); if (l) setSel(l); else setSel(null); load(); }} />}

      {create && (
        <Drawer title="New inquiry" label="New inquiry" onClose={() => setCreate(false)} size="form" z={55}
          footer={<>
            {createErr && <p role="alert" className="w-full text-sm text-rose-700">{createErr}</p>}
            <ControlButton variant="main" className="max-sm:h-11" onClick={createLead} busy={saving}>Log inquiry</ControlButton>
            <ControlButton className="max-sm:h-11" onClick={() => setCreate(false)}>Cancel</ControlButton>
          </>}>
          <InquiryFields value={cf} onChange={setCf} types={types} creating showSla />
        </Drawer>
      )}
      {showTypes && <TypesManager types={types} onClose={() => setShowTypes(false)} onChanged={loadTypes} />}
      {toast && <div role="status" className="fixed bottom-20 left-1/2 -translate-x-1/2 bg-ink-primary text-white text-xs font-semibold px-4 py-2.5 rounded-xl shadow-clay-drawer z-[70]">{toast}</div>}
    </Shell>
  );
}
